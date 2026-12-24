"""Picture subtitles (Blu-ray PGS, DVD VobSub) read into text.

PyAV decodes the subtitle stream of the video, each event is drawn black on white (the letters' light fill; their dark outline is left out),
and the pictures are stacked a page at a time for strata-models' `ocr` role (Tesseract, on the CPU). The whole file is read to get the
stream, which over the network takes from seconds (an episode) to a few minutes (a large film). Italics are not told apart."""

import os
import re
import tempfile
from typing import Any

import av
from PIL import Image
from strata_python.clients import models as service

PICTURE_CODECS = {"pgs", "hdmv_pgs_subtitle", "vobsub", "dvdsub", "dvd_subtitle"}
PER_PAGE = 30
GAP = 30  # white space under each cue on a page
MARGIN = 20
LONGEST = 10.0  # seconds a cue stays up when nothing says when it ends
READ_TIMEOUT = 120.0  # seconds without data before the read is given up

Palette = dict[int, tuple[int, int]]  # colour index -> (luminance, alpha)
Cue = tuple[float, float, Image.Image]


def pgs_colours(data: bytes, colours: Palette) -> None:
    """Add to `colours` what a PGS packet's palette segments (type 0x14: id, version, then index, Y, Cr, Cb, alpha) define."""
    i = 0
    while i + 3 <= len(data):
        kind, n = data[i], int.from_bytes(data[i + 1 : i + 3], "big")
        seg = data[i + 3 : i + 3 + n]
        i += 3 + n
        if kind == 0x14:
            for j in range(2, len(seg) - 4, 5):
                colours[seg[j]] = (seg[j + 1], seg[j + 4])


def dvd_colours(data: bytes, palette: list[tuple[int, ...]]) -> Palette:
    """A DVD subpicture's four colours: its control sequence picks them (0x03) from the track's 16 and sets their contrast (0x04)."""
    chosen, alpha = [0, 1, 2, 3], [0, 15, 15, 15]
    at = int.from_bytes(data[2:4], "big")
    seen: set[int] = set()
    while at not in seen and at + 4 <= len(data):
        seen.add(at)
        following = int.from_bytes(data[at + 2 : at + 4], "big")
        i = at + 4
        while i < len(data):
            command = data[i]
            i += 1
            if command in (0, 1, 2):
                continue
            if command in (3, 4) and i + 2 <= len(data):
                four = [data[i + 1] & 15, data[i + 1] >> 4, data[i] & 15, data[i] >> 4]
                i += 2
                if command == 3:
                    chosen = four
                else:
                    alpha = four
            elif command == 5:
                i += 6
            elif command == 6:
                i += 4
            else:
                break
        at = following
    out: Palette = {}
    for k in range(4):
        r, g, b = palette[chosen[k]] if chosen[k] < len(palette) else (255, 255, 255)
        out[k] = (int(0.299 * r + 0.587 * g + 0.114 * b), alpha[k] * 17)
    return out


def ink(indexed: Image.Image, colours: Palette) -> Image.Image:
    """Where the letters are (255) in a picture of colour indexes: opaque and light."""
    top = max((light for light, alpha in colours.values() if alpha > 128), default=255)
    least = max(top * 0.6, 60)
    lut = [255 if v in colours and colours[v][1] > 128 and colours[v][0] >= least else 0 for v in range(256)]
    return indexed.point(lut)


def _track_palette(extradata: bytes | None) -> list[tuple[int, ...]]:
    text = (extradata or b"").decode("latin1")
    if "palette:" not in text:
        return []
    line = text.split("palette:")[1].split("\n")[0]
    return [tuple(bytes.fromhex(x.strip().rjust(6, "0"))) for x in line.split(",") if x.strip()]


def cues(source: str, index: int, headers: str | None = None) -> list[Cue]:
    """(start, end, picture: black text on white) of each event of the video's stream `index`."""
    found: list[tuple[float, float | None, Image.Image]] = []
    options = {"headers": headers} if headers else {}
    with av.open(source, options=options, timeout=READ_TIMEOUT) as opened:
        container: Any = opened  # PyAV types little of what a subtitle stream gives
        stream: Any = container.streams[index]
        codec = stream.codec_context
        dvd = codec.name not in ("pgssub", "hdmv_pgs_subtitle")
        track = _track_palette(codec.extradata) if dvd else []
        colours: Palette = {}
        for packet in container.demux(stream):
            if packet.pts is None or packet.time_base is None:
                continue
            at = float(packet.pts * packet.time_base)
            raw = bytes(packet)
            if dvd and raw:
                colours = dvd_colours(raw, track or [(255, 255, 255)] * 16)
            elif raw:
                pgs_colours(raw, colours)
            frames: Any = packet.decode()
            rects: list[Any] = [r for f in frames for r in getattr(f, "rects", [f])]
            if found and found[-1][1] is None and at > found[-1][0] and (rects or not dvd):
                found[-1] = (found[-1][0], min(at, found[-1][0] + LONGEST), found[-1][2])
            parts: list[tuple[int, Image.Image]] = []
            for r in rects:
                if type(r).__name__ != "BitmapSubtitle" or r.width < 2 or r.height < 2:
                    continue
                plane = bytes(r.planes[0])
                line = len(plane) // r.height
                picture = Image.frombuffer("L", (r.width, r.height), plane, "raw", "L", line, 1)
                parts.append((r.y, ink(picture, colours)))
            if not parts:
                continue
            parts.sort(key=lambda p: p[0])
            page = Image.new(
                "L", (max(p.width for _, p in parts) + 2 * MARGIN, sum(p.height for _, p in parts) + 2 * MARGIN), 255
            )
            y = MARGIN
            for _, p in parts:
                page.paste(0, (MARGIN, y), p)
                y += p.height
            lasts = float(packet.duration * packet.time_base) if dvd and packet.duration else 0.0
            found.append((at, at + min(lasts, LONGEST) if lasts > 0 else None, page))
    return [(start, start + 4 if end is None else end, picture) for start, end, picture in found]


def tidy(text: str) -> str:
    """Tesseract's usual mistakes in subtitle type: a capital I read as `|` or `l`."""
    text = text.replace("|", "I").replace("—-", "-")
    text = re.sub(r"\bl(?=['’](m|ll|ve|d)\b)", "I", text)
    return re.sub(r"\bl(?=[bcdfgjkmnpqrstvwxz\s,.!?]|$)", "I", text)


def recognise(pictures: list[Image.Image], priority: service.Priority) -> list[str]:
    """The text of each picture, asked a page of them at a time. Raises service.Unavailable or JobFailed."""
    with tempfile.TemporaryDirectory() as tmp:
        pages: list[list[tuple[int, int]]] = []  # each page's (top, bottom) bands
        paths: list[str] = []
        for first in range(0, len(pictures), PER_PAGE):
            some = pictures[first : first + PER_PAGE]
            page = Image.new("L", (max(p.width for p in some), sum(p.height + GAP for p in some)), 255)
            y = 0
            bands: list[tuple[int, int]] = []
            for p in some:
                page.paste(p, (0, y))
                bands.append((y, y + p.height + GAP))
                y += p.height + GAP
            paths.append(os.path.join(tmp, f"page{len(paths):04d}.png"))
            page.save(paths[-1])
            pages.append(bands)
        answers = service.run_many("ocr", [dict(path=p, psm=6) for p in paths], "tubes", priority)
    out: list[str] = []
    for bands, answer in zip(pages, answers, strict=True):
        if isinstance(answer, service.JobFailed):
            raise answer
        lines: list[Any] = answer["lines"]
        for top, bottom in bands:
            # a box is (x, y, width, height)
            inside = [str(line["text"]) for line in lines if top <= line["box"][1] + line["box"][3] / 2 < bottom]
            out.append("\n".join(tidy(t.strip()) for t in inside if t.strip()))
    return out


def read(
    source: str, index: int, headers: str | None = None, priority: service.Priority = "low"
) -> list[tuple[float, float, str]]:
    """(start, end, text) of the picture subtitles in the video's stream `index`."""
    found = cues(source, index, headers)
    if not found:
        return []
    out: list[tuple[float, float, str]] = []
    for (start, end, _), text in zip(found, recognise([p for _, _, p in found], priority), strict=True):
        if out and out[-1][2] == text and start - out[-1][1] < 0.1:  # one line drawn twice, as a fade does
            out[-1] = (out[-1][0], end, text)
        elif text:
            out.append((start, end, text))
    return out
