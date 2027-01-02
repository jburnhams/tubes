"""English subtitles for a library video, as WebVTT files the player loads beside the stream.

Fetched when the video is first watched, apart from the video's own fetch (so a copy already cached gets them too, and a failure here never
affects playback), and kept under `data_dir/subtitles/<video>`: they are small and outlive the cached copy. Each source's own form is turned
into WebVTT:

  iPlayer  the BBC's TTML (mediaselector's `captions`), keeping the colour it gives each speaker as a cue class (`<c.yellow>`).
  YouTube  yt-dlp's `json3`: the uploader's English captions, else YouTube's automatic ones (those of the original speech when it is
           English, else its machine translation). json3 rather than VTT, whose automatic captions repeat each line as it rolls.
  Plex     the file's English text track (not a "forced" one, which only translates foreign lines): a file beside the video is downloaded, one
           inside it is taken out by ffmpeg, which reads the whole file (about a minute for a large film). Where the only English ones are
           pictures (PGS, VobSub), they are read by OCR (subtitle_ocr.py).

A video found to have none is asked about again after `RECHECK` (captions are added after upload)."""

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from strata_python.clients import models as service
from strata_python.files import write_json_atomic

from tubes import cache, fetcher, iplayer, oak, plex, settings, subtitle_ocr, ytdlp
from tubes.db import Row
from tubes.shape import Json, arr, obj, objs

FOLDER = "subtitles"  # under the data folder
INDEX = "index.json"
RECHECK = timedelta(days=1)
RETRY_SECONDS = 300  # a fetch that failed is not tried again for this long
FILE = re.compile(r"^en(-\d)?\.vtt$")
MOST = 5  # tracks kept of one video
# Only English is shown, but a source often has several: the first of these it has is taken, then any other `en-...`. A person's captions
# (the uploader's, or a file's) always go before automatic ones.
ENGLISH = ("en-gb", "en", "en-us", "en-au", "en-ca", "en-ie")
TEXT_CODECS = {"srt", "subrip", "ass", "ssa", "mov_text", "webvtt", "vtt"}
EXTRACT_TIMEOUT = 900
COLOURS = {
    "#ffff00": "yellow",
    "#00ffff": "cyan",
    "#00ff00": "lime",
}  # the BBC's speaker colours (white is the default)

_lock = threading.Lock()
_running: set[str] = set()
_failed: dict[str, float] = {}  # video_id -> when its fetch failed (time.monotonic)


def folder(video_id: str) -> str:
    return os.path.join(settings.data_dir(), FOLDER, cache.folder_name(video_id))


def file_path(video_id: str, name: str) -> str | None:
    """The path of one of a video's subtitle files, or None (nothing else is served)."""
    if not FILE.match(name):
        return None
    p = os.path.join(folder(video_id), name)
    return p if os.path.isfile(p) else None


def _index(video_id: str) -> Row | None:
    try:
        with open(os.path.join(folder(video_id), INDEX), encoding="utf8") as f:
            return obj(json.load(f))
    except (OSError, ValueError):
        return None


def status(video_id: str, start: bool = True) -> Row:
    """{state, tracks}: `ready` with what there is (possibly nothing), `fetching` while it is being asked for (ask again), or `failed`. With
    `start`, a video not yet asked about (or with none, a day ago) is fetched in the background."""
    found = _index(video_id)
    if found and (found.get("tracks") or cache.utcnow() - datetime.fromisoformat(found["checked"]) < RECHECK):
        return dict(state="ready", tracks=found.get("tracks") or [])
    with _lock:
        if video_id in _running:
            return dict(state="fetching", tracks=[])
        if time.monotonic() - _failed.get(video_id, -RETRY_SECONDS) < RETRY_SECONDS:
            return dict(state="failed", tracks=[])
        if not start:
            return dict(state="ready", tracks=[])
        _running.add(video_id)
    threading.Thread(target=_run, args=(video_id, "high"), name=f"subtitles-{video_id}", daemon=True).start()
    return dict(state="fetching", tracks=[])


def wanted(video_id: str) -> bool:
    """Whether asking now would fetch something: not yet asked about (or with none, a day ago), not being fetched and not just failed."""
    found = _index(video_id)
    if found and (found.get("tracks") or cache.utcnow() - datetime.fromisoformat(found["checked"]) < RECHECK):
        return False
    with _lock:
        return video_id not in _running and time.monotonic() - _failed.get(video_id, -RETRY_SECONDS) >= RETRY_SECONDS


def warm(video_id: str, again: bool = False) -> str | None:
    """Fetch a video's subtitles here and now, ahead of a play (prefetch.py), when they are wanted (`again`: whatever was found before);
    returns why it failed, if it did."""
    if not again and not wanted(video_id):
        return None
    with _lock:
        if video_id in _running:
            return None
        _running.add(video_id)
    return _run(video_id)


def _run(video_id: str, priority: service.Priority = "low") -> str | None:
    try:
        fetch(video_id, priority)
    except Exception as e:  # a thread's error would otherwise be lost, and playback never depends on this
        print(f"tubes: subtitles of {video_id}: {plex.redact(str(e))}", flush=True)
        with _lock:
            _failed[video_id] = time.monotonic()
        return plex.redact(str(e))
    finally:
        with _lock:
            _running.discard(video_id)
    return None


def fetch(video_id: str, priority: service.Priority = "low") -> list[Row]:
    """Ask the video's source for its English subtitles now, write them as WebVTT and return the tracks. Raises when the source cannot be
    asked (nothing is recorded, so it is asked again)."""
    where = fetcher.platform(video_id)
    if where == "iplayer":
        found = _iplayer(video_id)
    elif where == "oak":
        found = _oak(video_id)
    elif where == "plex":
        found = _plex(video_id, priority)
    else:
        found = _youtube(video_id)
    out = folder(video_id)
    os.makedirs(out, exist_ok=True)
    tracks: list[Row] = []
    for name, label, text in found:
        if "-->" not in text:
            continue
        with open(os.path.join(out, name), "w", encoding="utf8") as f:
            f.write(text)
        tracks.append(dict(file=name, language="en", label=label))
    write_json_atomic(os.path.join(out, INDEX), dict(checked=cache.utcnow().isoformat(), tracks=tracks))
    with _lock:
        _failed.pop(video_id, None)
    return tracks


Found = list[tuple[str, str, str]]  # (file name, label, WebVTT), the preferred one first

REGIONS = {"gb": "British", "us": "American", "au": "Australian", "ca": "Canadian", "ie": "Irish", "in": "Indian"}


def _label(tag: str, *notes: str) -> str:
    """`English`, `English (American)`, `English (SDH)`: what tells a track from the others."""
    region = tag.lower().replace("_", "-").partition("-")[2].partition("-")[0]
    told = [n for n in (REGIONS.get(region), *notes) if n]
    return f"English ({', '.join(told)})" if told else "English"


def _numbered(tracks: list[tuple[str, str]]) -> Found:
    """(label, WebVTT) in order of preference as files: en.vtt, en-2.vtt... with labels that differ (the player remembers one by its label)."""
    out: Found = []
    seen: dict[str, int] = {}
    for label, text in tracks[:MOST]:
        seen[label] = seen.get(label, 0) + 1
        name = f"en-{len(out) + 1}.vtt" if out else "en.vtt"
        out.append((name, label if seen[label] == 1 else f"{label} {seen[label]}", text))
    return out


def timestamp(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def vtt(cues: list[tuple[float, float, str]]) -> str:
    """A WebVTT file of (start, end, text) cues; the text is already escaped."""
    return "WEBVTT\n" + "".join(f"\n{timestamp(a)} --> {timestamp(b)}\n{t}\n" for a, b, t in cues if b > a and t)


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _lines(text: str) -> str:
    """Cue text with its blank lines gone (one would end the cue) and its spaces tidied."""
    return "\n".join(t for t in (" ".join(line.split()) for line in text.split("\n")) if t)


# Oak


def _oak(video_id: str) -> Found:
    slug = str((oak.held(video_id) or {}).get("slug") or "")
    if not slug:
        return []
    got = oak.call(f"lessons/{slug}/transcript", missing=True)
    return _numbered([("English", str(got["vtt"]))]) if got and got.get("vtt") else []


# iPlayer


def _seconds(value: str | None) -> float | None:
    """A TTML time: `00:01:02.500` or `62.5s`."""
    if not value:
        return None
    try:
        if value.endswith("s") and not value.endswith("ms"):
            return float(value[:-1])
        h, m, s = value.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def from_ttml(text: str) -> str:
    root = ET.fromstring(text)  # noqa: S314 (expat refuses entity expansion bombs; the stdlib fetches no external ones)
    colours: dict[str, str] = {}
    for el in root.iter():
        if _local(el.tag) == "style":
            colour = next((v for k, v in el.attrib.items() if _local(k) == "color"), "")[:7].lower()
            ident = next((v for k, v in el.attrib.items() if _local(k) == "id"), None)
            if ident and colour in COLOURS:
                colours[ident] = COLOURS[colour]

    def inner(el: ET.Element) -> str:
        out = escape(re.sub(r"\s+", " ", el.text or ""))
        for child in el:
            if _local(child.tag) == "br":
                out += "\n"
            else:
                body = inner(child)
                colour = colours.get(child.get("style", ""))
                out += f"<c.{colour}>{body}</c>" if colour and body.strip() else body
            out += escape(re.sub(r"\s+", " ", child.tail or ""))
        return out

    cues: list[tuple[float, float, str]] = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        start, end = _seconds(p.get("begin")), _seconds(p.get("end"))
        if start is None or end is None:
            continue
        cues.append((start, end, _lines(inner(p).strip())))
    return vtt(cues)


def _iplayer(video_id: str) -> Found:
    text = iplayer.captions(video_id)
    return [("en.vtt", "English", from_ttml(text))] if text else []


# YouTube


def preference(tag: str) -> int | None:
    """Where a language tag stands among the English variants (lower is better), or None when it is not English."""
    tag = tag.lower().replace("_", "-")
    if tag == "eng":
        tag = "en"
    if tag in ENGLISH:
        return ENGLISH.index(tag)
    return len(ENGLISH) if tag.startswith("en-") else None


def _english(keys: Json) -> list[str]:
    ranked = sorted((rank, k) for k in keys if (rank := preference(k)) is not None)
    return [k for _, k in ranked]


def choose_youtube(info: Json) -> list[tuple[str, bool]]:
    """(yt-dlp's language key, automatic) of each English track to take from a probe: the uploader's, best variant first, then one automatic."""
    manual = [(k, False) for k in _english(obj(info.get("subtitles")))][: MOST - 1]
    auto = obj(info.get("automatic_captions"))
    taken = {k for k, _ in manual}
    # `en-orig` is the speech itself, before a translation into any variant
    keys = (["en-orig"] if "en-orig" in auto else []) + _english(auto)
    return manual + [(k, True) for k in keys if k not in taken][:1]


def from_json3(text: str, automatic: bool = False) -> str:
    events = [
        (
            e.get("tStartMs", 0) / 1000,
            e.get("dDurationMs", 0) / 1000,
            "".join(s.get("utf8", "") for s in objs(e.get("segs"))),
        )
        for e in objs(obj(json.loads(text)).get("events"))
    ]
    events = [e for e in events if e[2].strip()]
    cues: list[tuple[float, float, str]] = []
    for i, (start, length, words) in enumerate(events):
        end = start + length
        if automatic and i + 1 < len(events):  # automatic captions stay up while the next line rolls in
            end = min(end, events[i + 1][0])
        cues.append((start, end, _lines(escape(words))))
    return vtt(cues)


def _youtube(video_id: str) -> Found:
    url = ytdlp.watch_url(video_id)
    info = ytdlp.probe(url, auto_client=True)
    chosen = choose_youtube(info)
    if not chosen:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        probe = os.path.join(tmp, "probe.json")
        write_json_atomic(probe, info, indent=None)
        cmd = [
            *ytdlp.base_command(auto_client=True),
            "--skip-download",
            *(["--write-subs"] if any(not auto for _, auto in chosen) else []),
            *(["--write-auto-subs"] if any(auto for _, auto in chosen) else []),
            "--sub-langs",
            ",".join(re.escape(key) for key, _ in chosen),
            "--sub-format",
            "json3",
            "--load-info-json",
            probe,
            "-o",
            os.path.join(tmp, "sub"),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=ytdlp.PROBE_TIMEOUT)  # noqa: S603
        tracks: list[tuple[str, str]] = []
        for key, automatic in chosen:
            got = os.path.join(tmp, f"sub.{key}.json3")
            if os.path.isfile(got):
                with open(got, encoding="utf8") as f:
                    text = from_json3(f.read(), automatic)
                # a channel's own track key (`en-uYU-mmqFLq8`) is not a region
                tracks.append((_label(key, "automatic") if automatic else _label(key), text))
        if not tracks:
            raise ytdlp.YtdlpError(ytdlp.last_error(p.stderr) or "yt-dlp wrote no subtitles.")
    return _numbered(tracks)


# Plex


def _tag(stream: Json) -> str:
    return str(stream.get("languageTag") or stream.get("languageCode") or "")


def _sdh(stream: Json) -> bool:
    """For the hard of hearing: Plex's flag, or the file's own name for the track (`SDH`), which is often all there is."""
    return bool(stream.get("hearingImpaired")) or "sdh" in str(stream.get("title") or "").lower()


def choose_plex(streams: list[Json]) -> list[Json]:
    """The streams to use of a file's, the preferred first: each English text one that is not forced, the best variant (ENGLISH), then a file beside the video before
    one inside it, and one that is not for the hard of hearing before one that is."""
    english = [
        s
        for s in streams
        if s.get("streamType") == 3
        and preference(_tag(s)) is not None
        and str(s.get("codec") or "").lower() in TEXT_CODECS
        and not s.get("forced")
        and (s.get("key") or isinstance(s.get("index"), int))
    ]
    english.sort(key=lambda s: (preference(_tag(s)), not s.get("key"), _sdh(s), s.get("index") or 0))
    return english[:MOST]


def choose_picture(streams: list[Json]) -> Json | None:
    """The English picture stream to read when there is no text one: inside the file, not forced, the best variant, not SDH first."""
    pictures = [
        s
        for s in streams
        if s.get("streamType") == 3
        and preference(_tag(s)) is not None
        and str(s.get("codec") or "").lower() in subtitle_ocr.PICTURE_CODECS
        and not s.get("forced")
        and not s.get("key")
        and isinstance(s.get("index"), int)
    ]
    pictures.sort(key=lambda s: (preference(_tag(s)), _sdh(s), s["index"]))
    return pictures[0] if pictures else None


def extract_command(source: str, outputs: list[tuple[int | None, str]], headers: str | None = None) -> list[str]:
    """ffmpeg turning a text subtitle file (one output, index None), or streams of a video (by index), into WebVTT files, in one read."""
    cmd = [settings.get("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    cmd += [*(["-headers", headers] if headers else []), "-i", source]
    for index, out in outputs:
        cmd += [*(["-map", f"0:{index}"] if index is not None else []), "-f", "webvtt", out]
    return cmd


def _convert(source: str, outputs: list[tuple[int | None, str]], headers: str | None = None) -> list[str]:
    cmd = extract_command(source, outputs, headers)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=EXTRACT_TIMEOUT)  # noqa: S603
    if p.returncode != 0:
        raise plex.PlexError(plex.redact(ytdlp.last_error(p.stderr)) or "ffmpeg could not read the subtitles.")
    texts: list[str] = []
    for _, out in outputs:
        with open(out, encoding="utf8") as f:
            texts.append(re.sub(r"\{\\[^}]*\}|</?font[^>]*>", "", f.read()))  # styling that SubRip and ASS files carry
    return texts


def _part(video_id: str) -> Json:
    """The file Plex has for a video, with its streams."""
    base = fetcher.base_id(video_id)
    m = plex.item(plex.rating_key(base))
    media = objs(obj(m).get("Media"))
    parts = objs(media[0].get("Part")) if media else []
    part = parts[0] if parts else None
    if part is None:
        raise plex.PlexError("Plex has no file for this video.")
    return part


def needs_reading(video_id: str) -> bool:
    """Whether a Plex video's English subtitles are only pictures, and have not been read."""
    found = _index(video_id)
    if found and found.get("tracks"):
        return False
    streams = [obj(x) for x in arr(_part(video_id).get("Stream"))]
    return not choose_plex(streams) and choose_picture(streams) is not None


def _plex(video_id: str, priority: service.Priority) -> Found:
    part = _part(video_id)
    streams = [obj(x) for x in arr(part.get("Stream"))]
    chosen = choose_plex(streams)
    picture = None if chosen else choose_picture(streams)
    if picture is not None:
        url, index = plex.file_url(part.get("key")), int(picture["index"])
        read = subtitle_ocr.read(url, index, plex.headers(), priority)
        text = vtt([(a, b, _lines(escape(t))) for a, b, t in read])
        return [("en.vtt", _label(_tag(picture), "SDH" if _sdh(picture) else ""), text)]
    with tempfile.TemporaryDirectory() as tmp:
        texts: dict[int, str] = {}  # by place in `chosen`
        inside: list[tuple[int, int]] = []  # (place, stream index)
        for n, s in enumerate(chosen):
            if not s.get("key"):
                inside.append((n, int(s["index"])))
                continue
            data = plex.download(str(s["key"]))
            try:
                decoded = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                decoded = data.decode("cp1252", "replace")  # older SubRip files
            source = os.path.join(tmp, f"in{n}." + ("ass" if str(s.get("codec")).lower() in ("ass", "ssa") else "srt"))
            with open(source, "w", encoding="utf8") as f:
                f.write(decoded)
            texts[n] = _convert(source, [(None, os.path.join(tmp, f"out{n}.vtt"))])[0]
        if inside:
            outputs: list[tuple[int | None, str]] = [(index, os.path.join(tmp, f"out{n}.vtt")) for n, index in inside]
            got = _convert(plex.file_url(part.get("key")), outputs, plex.headers())
            texts.update({n: text for (n, _), text in zip(inside, got, strict=True)})
    return _numbered([(_label(_tag(s), "SDH" if _sdh(s) else ""), texts[n]) for n, s in enumerate(chosen)])
