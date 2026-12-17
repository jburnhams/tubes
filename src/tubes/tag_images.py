"""A tag value's picture: one picture of one of its videos, chosen once, scaled small and kept on disk, so a type's page loads 200 small files from
here instead of 200 full-size ones from YouTube, iPlayer or Plex, and a value keeps its picture between visits. The choice avoids a video (and a
picture) that a sibling value of the same type already shows, so a type's page does not repeat one picture, unless a value has no other.

A picture is made the first time it is asked for (or by `warm`, which tag-sync runs), and only made again when its file is missing; the file
beside it names the video it is of. `forget` removes those of values that are gone."""

import hashlib
import json
import os
import random
import subprocess
import threading
import urllib.parse
import urllib.request

from tubes import db, library, plex, settings
from tubes.db import Row

FOLDER = "tag-images"  # under the data folder: <type>/<hash of the key>.jpg, and .json beside it ({"video", "source"})
WIDTH = 480
TRIES = 8  # candidates tried for a value before it goes without
_LOCK = threading.Lock()  # the choice looks at what siblings chose, so two at once would pick the same


def _path(type_slug: str, key: str) -> str:
    h = hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:20]
    return os.path.join(settings.data_dir(), FOLDER, type_slug, h)


def address(type_slug: str, key: str) -> str:
    """Where a browser asks for a value's picture (relative, like Plex's)."""
    return f"api/tags/{urllib.parse.quote(type_slug, safe='')}/{urllib.parse.quote(key, safe='')}/image"


def _candidates(type_slug: str, key: str) -> list[Row]:
    """The videos of a value that can be shown and have a picture, in a random order: `[{id, thumbnail}]`."""
    ok, args = library.shown(_now())
    with db.connect() as con:
        found = db.rows(
            con.execute(
                f"""SELECT DISTINCT v.id, v.thumbnail FROM (
                      SELECT v.* FROM item_tags t JOIN videos v ON v.id = t.owner_id WHERE t.type = ? AND t.key = ? AND t.owner = 'video'
                      UNION
                      SELECT v.* FROM item_tags t JOIN videos v ON v.channel_id = t.owner_id WHERE t.type = ? AND t.key = ? AND t.owner = 'channel') v
                    LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                    WHERE v.thumbnail IS NOT NULL AND {ok}""",  # noqa: S608
                [type_slug, key, type_slug, key, *args],
            )
        )
    random.shuffle(found)
    return found


def _now() -> str:
    from tubes import cache

    return cache.stamp()


def _used(type_slug: str) -> tuple[set[str], set[str]]:
    """The videos and pictures the type's values already show."""
    folder = os.path.dirname(_path(type_slug, "x"))
    videos: set[str] = set()
    sources: set[str] = set()
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        if name.endswith(".json"):
            try:
                with open(os.path.join(folder, name)) as f:
                    j = json.load(f)
            except (OSError, ValueError):
                continue
            videos.add(j.get("video", ""))
            sources.add(j.get("source", ""))
    return videos, sources


def _fetch(source: str) -> bytes:
    """A picture's bytes: from Plex by its path, else from its address."""
    if source.startswith("api/plex/image?"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(source).query)
        return plex.image_bytes(q["path"][0])
    if not source.startswith(("http://", "https://")):
        raise OSError("not a picture address")
    req = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        data = r.read(10_000_001)
    if len(data) > 10_000_000:
        raise OSError("the picture is too big")
    return data


def _scale(data: bytes, out: str) -> None:
    """Scale to `WIDTH` wide as a JPEG at `out` (ffmpeg, as Plex's pictures are)."""
    p = subprocess.run(  # noqa: S603
        [
            settings.get("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            "pipe:0",
            "-vf",
            f"scale='min({WIDTH},iw)':-2",
            "-frames:v",
            "1",
            "-q:v",
            "4",
            "-f",
            "mjpeg",
            out,
        ],
        input=data,
        capture_output=True,
        timeout=60,
    )
    if p.returncode != 0 or not os.path.exists(out):
        raise OSError("the picture could not be scaled")


def image(type_slug: str, key: str) -> str | None:
    """The file of a value's picture, made when it is missing; None when no video of the value has a picture that can be fetched."""
    base = _path(type_slug, key)
    with _LOCK:
        if os.path.exists(base + ".jpg"):
            return base + ".jpg"
        used_videos, used_sources = _used(type_slug)
        found = _candidates(type_slug, key)
        fresh = [c for c in found if c["id"] not in used_videos and c["thumbnail"] not in used_sources]
        for c in (fresh + [c for c in found if c not in fresh])[:TRIES]:
            os.makedirs(os.path.dirname(base), exist_ok=True)
            tmp = f"{base}.{os.getpid()}.tmp.jpg"
            try:
                _scale(_fetch(c["thumbnail"]), tmp)
            except (OSError, subprocess.SubprocessError, plex.PlexError, ValueError):
                if os.path.exists(tmp):
                    os.remove(tmp)
                continue
            with open(base + ".json", "w") as f:
                json.dump({"video": c["id"], "source": c["thumbnail"]}, f)
            os.replace(tmp, base + ".jpg")
            return base + ".jpg"
    return None


def _one(value: tuple[str, str]) -> str | None:
    return image(value[0], value[1])


def warm(workers: int = 4) -> int:
    """Make the pictures of every value that has none (tag-sync runs this); returns how many were made."""
    from concurrent.futures import ThreadPoolExecutor

    with db.connect() as con:
        values: list[tuple[str, str]] = [
            (r["type"], r["key"]) for r in db.rows(con.execute("SELECT type, key FROM tag_values ORDER BY type, key"))
        ]
    missing = [v for v in values if not os.path.exists(_path(*v) + ".jpg")]
    with ThreadPoolExecutor(workers) as pool:
        return sum(1 for f in pool.map(_one, missing) if f)


def forget() -> int:
    """Remove the pictures of values that are gone; returns how many."""
    with db.connect() as con:
        keep = {_path(r["type"], r["key"]) for r in db.rows(con.execute("SELECT type, key FROM tag_values"))}
    root = os.path.join(settings.data_dir(), FOLDER)
    removed = 0
    for folder, _, names in os.walk(root):
        for name in names:
            base = os.path.join(folder, name).rsplit(".", 1)[0]
            if base not in keep:
                os.remove(os.path.join(folder, name))
                removed += name.endswith(".jpg")
    return removed
