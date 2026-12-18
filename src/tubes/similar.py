"""Similar videos: the nearest neighbours of a video's text embedding (the Watch page's Similar list).

Each video's text (its channel, title and the start of its description) is turned into a vector by strata-models' `text-embed` role (the model MODEL, the role's default), by `tubes embed` after each sync for the videos
that have none, and kept in the `embeddings` table as unit-length float16 bytes, tagged with the model, so a new model means embedding again and
the old rows are ignored until then. Here only the vectors are read: the matrix is held in memory (the library of 220,000 videos is 900 MB as float32) and renewed after REFRESH seconds, and one video's
neighbours are one matrix-vector product.

Titles count twice: a sequel should come first (Toy Story 2 for Toy Story), which the embedding mostly does but not always, so the words two titles share add TITLE_WEIGHT of their Dice overlap to the cosine.

Why this text and no more: tested against the watch history (the next video watched in a sitting, ranked among everything ever watched, across
channels), the sentence models beat TF-IDF about three times over, the four `text-embed` models served by strata-models differed by little (cross-channel recall@10: embeddinggemma-300m 0.080, nomic-embed 0.080, bge-m3 0.075, qwen3-embedding-0.6b 0.062; the default, bge-m3, is kept for one model across the apps), thumbnails (CLIP) added nothing, a
description's boilerplate did no harm (its start helps, its end does not), and taking each channel's average out hurt, as the channel is part of what
is alike (docs, tubes log 2026-12-18).

What `similar` then does with the raw neighbours, which a list to watch from needs and a ranking does not:
  - only what the lists show (`library.shown`), never the video itself
  - near copies (a re-upload, a live stream and its recording, the same title in another language: cosine above NEAR_COPY to one already chosen)
    count once
  - at most PER_CHANNEL from one channel, this video's own channel included, so a list is not one channel's other episodes (a channel of templated titles can
    fill the nearest thousand: the nearest READ are read and each channel's best PRE_CAP kept before anything else is looked at)
"""

import datetime
import logging
import re
import threading
import time
from typing import Any

import numpy as np
from numpy.typing import NDArray
from strata_python.clients import models as service

from tubes import db, library
from tubes.db import Row

LOG = logging.getLogger(__name__)
MODEL = "bge-m3"  # the `text-embed` role's default, named in every call so that a changed default cannot mix two models' vectors: follow it by changing this and embedding again
DIMENSIONS = 1024
BATCH = 64
SNIPPET = 300  # characters of the description that go into the text
NEAR_COPY = 0.98  # distinct episodes of one series reach 0.96, a re-upload 0.99 and up
PER_CHANNEL = 3
READ = 5000  # nearest rows looked at, to take each channel's best few from: one templated channel can fill the nearest thousand
PRE_CAP = (
    10  # distinct videos kept from one channel before the library's filters take theirs out (PER_CHANNEL of them stay)
)
PRE_COPIES = 3  # near copies of those, kept as well: one stands in when the one it copies is hidden
CANDIDATES = (
    400  # videos kept from those READ, best first, to be checked against the library's filters and the rules above
)
TITLE_WEIGHT = 0.25  # what a title's shared words add to the cosine (tested on the watch history: a little better, and a sequel comes first)
TITLE_SKIP = frozenset(
    [
        "the",
        "a",
        "an",
        "of",
        "and",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "at",
        "is",
        "it",
        "my",
        "me",
        "you",
        "i",
        "we",
        "our",
        "your",
        "his",
        "her",
        "their",
        "this",
        "that",
        "these",
        "those",
        "from",
        "as",
        "or",
        "vs",
        "full",
        "official",
        "video",
        "videos",
        "new",
        "best",
        "ii",
        "iii",
        "iv",
        "v",
        "vi",
        "vii",
        "viii",
        "ix",
        "x",
    ]
)  # words, and Roman numerals, that say nothing of which title it is
REFRESH = 600.0  # seconds before the matrix is read again (new embeddings come in with each sync)

_lock = threading.Lock()
_held: tuple[float, list[str], dict[str, int], NDArray[np.float32], list[int]] | None = (
    None  # (read at, ids, id -> row, matrix, each row's channel as a number)
)


def text(channel: str | None, title: str, description: str | None) -> str:
    """What a video's embedding is made from."""
    return f"{channel or ''}: {title}. {(description or '')[:SNIPPET]}"


def words(title: str) -> frozenset[str]:
    """The words of a title that tell it from others: letters only (no numbers, so a sequel's \"2\" is no difference), without TITLE_SKIP."""
    return frozenset(w for w in re.findall(r"[^\W\d_]{2,}", title.lower()) if w not in TITLE_SKIP)


def title_match(a: frozenset[str], b: frozenset[str]) -> float:
    """0 to 1: how much of two titles' words are shared (Dice), 1 for the same words, as a film and its sequel have."""
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def pack(vector: NDArray[Any]) -> bytes:
    v = np.asarray(vector, dtype=np.float32)
    length = float(np.sqrt(float((v * v).sum()))) or 1.0
    return bytes((v / length).astype("<f2").tobytes())


def save(vectors: dict[str, NDArray[Any]], now: str | None = None) -> int:
    """Keep these videos' vectors (made by MODEL), replacing any earlier."""
    at = now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    with db.connect() as con:
        for video_id, vector in vectors.items():
            con.execute("DELETE FROM embeddings WHERE video_id = ?", (video_id,))
            con.execute(
                "INSERT INTO embeddings (video_id, model, vector, at) VALUES (?, ?, ?, ?)",
                (video_id, MODEL, pack(vector), at),
            )
    return len(vectors)


def missing(limit: int) -> list[Row]:
    """Up to `limit` videos the library still offers (not gone) that have no vector of this model: `{id, channel, title, description}`, newest first."""
    with db.connect() as con:
        return db.rows(
            con.execute(
                "SELECT v.id, c.title AS channel, v.title, v.description FROM videos v LEFT JOIN channels c ON c.id = v.channel_id"
                " LEFT JOIN embeddings e ON e.video_id = v.id AND e.model = ? WHERE v.gone IS NULL AND e.video_id IS NULL"
                " ORDER BY v.published DESC, v.id LIMIT ?",
                (MODEL, limit),
            )
        )


def forget() -> None:
    """Drop the held matrix (tests). The server otherwise reads it again every REFRESH seconds, which is how vectors made by `scripts/embed.py` reach it."""
    global _held
    with _lock:
        _held = None


def _matrix() -> tuple[list[str], dict[str, int], NDArray[np.float32], list[int]]:
    global _held
    with _lock:
        if _held is None or time.monotonic() - _held[0] > REFRESH:
            with db.connect() as con:
                found = con.execute(
                    "SELECT e.video_id, e.vector, COALESCE(v.channel_id, '') FROM embeddings e LEFT JOIN videos v ON v.id = e.video_id WHERE e.model = ?",
                    (MODEL,),
                ).fetchall()
            ids = [r[0] for r in found]
            codes: dict[str, int] = {}
            chan = [codes.setdefault(r[2], len(codes)) for r in found]
            m = np.empty((len(found), DIMENSIONS), dtype=np.float32)
            for i, r in enumerate(found):
                m[i] = np.frombuffer(bytes(r[1]), dtype="<f2")  # pyright: ignore[reportUnknownMemberType]
            _held = (time.monotonic(), ids, {v: i for i, v in enumerate(ids)}, m, chan)
        return _held[1], _held[2], _held[3], _held[4]


def similar(video_id: str, count: int = 12, now: str | None = None) -> list[Row]:
    """Up to `count` videos like this one, most alike first (each a library row, as every list's), each with its `similarity` 0 to 1; empty when the
    video has no vector yet."""
    ids, where, m, chan = _matrix()
    if video_id not in where:
        return []
    q = m[where[video_id]]
    scores = m @ q
    scores[where[video_id]] = -1.0
    k = min(READ, len(ids) - 1)
    if k < 1:
        return []
    near: list[int] = [int(i) for i in scores.argpartition(-k)[-k:]]  # pyright: ignore[reportUnknownMemberType]
    top: list[int] = []
    kept: dict[int, list[int]] = {}  # channel -> its distinct rows kept so far
    copies: dict[int, int] = {}  # channel -> near copies kept (a copy stands in when the one it copies is hidden)
    for i in sorted(near, key=lambda i: -float(scores[i])):
        same = kept.setdefault(chan[i], [])
        if same and float((m[same] @ m[i]).max()) > NEAR_COPY:
            if copies.get(chan[i], 0) >= PRE_COPIES:
                continue
            copies[chan[i]] = copies.get(chan[i], 0) + 1
        elif len(same) >= PRE_CAP:
            continue  # a channel's near copies of one another count once here too, or its distinct episodes ranked lower would never be looked at
        else:
            same.append(i)
        top.append(i)
        if len(top) >= CANDIDATES:
            break
    ok, args = library.shown(now)
    wanted: list[str] = [ids[i] for i in top]
    with db.connect() as con:
        mine = con.execute("SELECT title FROM videos WHERE id = ?", (video_id,)).fetchone()
        found = {
            r["id"]: library.api_row(r)
            for r in db.rows(
                con.execute(
                    f"SELECT {library.VIDEO_COLUMNS} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id"  # noqa: S608
                    f" WHERE {ok} AND v.id IN ({', '.join('?' * len(wanted))})",
                    [*args, *wanted],
                )
            )
        }
    mine_words = words(mine[0] or "") if mine else frozenset[str]()
    final = {
        i: float(scores[i]) + TITLE_WEIGHT * title_match(mine_words, words(found[ids[i]]["title"]))
        for i in top
        if ids[i] in found
    }
    per: dict[str, int] = {}
    chosen: list[int] = []
    out: list[Row] = []
    for i in sorted(final, key=lambda i: -final[i]):
        r = found[ids[i]]
        if per.get(r["channel_id"], 0) >= PER_CHANNEL or (chosen and float((m[chosen] @ m[i]).max()) > NEAR_COPY):
            continue
        per[r["channel_id"]] = per.get(r["channel_id"], 0) + 1
        chosen.append(i)
        out.append(dict(r, similarity=round(min(final[i], 1.0), 3)))
        if len(out) >= count:
            break
    return out


def embed_missing(limit: int = 0, now: str | None = None) -> int:
    """Embed videos that have no vector of MODEL yet, newest first, `limit` of them (0: all), through strata-models at low priority; how many were made.
    Raises service.Unavailable or service.JobFailed when the service gives no answer (what was made before it is kept)."""
    done = 0
    while not limit or done < limit:
        rows = missing(min(BATCH * 8, limit - done) if limit else BATCH * 8)
        if not rows:
            break
        made = service.embed_text(
            [text(r["channel"], r["title"], r["description"]) for r in rows], "tubes", "low", MODEL, batch=BATCH
        )
        done += save({r["id"]: np.asarray(v, dtype=np.float32) for r, v in zip(rows, made.vectors, strict=True)}, now)
    return done
