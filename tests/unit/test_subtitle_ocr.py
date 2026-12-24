import pytest
from PIL import Image
from strata_python.clients import models as service

from tubes import plex, subtitle_ocr, subtitle_queue, subtitles


@pytest.fixture(autouse=True)
def nothing_remembered():
    subtitles._failed.clear()
    subtitles._running.clear()


def segment(at, kind, body):
    return b"PG" + int(at * 90000).to_bytes(4, "big") + bytes(4) + bytes([kind]) + len(body).to_bytes(2, "big") + body


def shown(at, number, width=40, height=10):
    """A PGS display set showing one white rectangle."""
    pcs = bytes.fromhex("07800438 10") + number.to_bytes(2, "big") + bytes.fromhex("80 00 00 01 0000 00 00 0064 0064")
    wds = bytes.fromhex("01 00 0064 0064") + width.to_bytes(2, "big") + height.to_bytes(2, "big")
    pds = bytes([0, 0, 1, 235, 128, 128, 255])  # colour 1: white, opaque
    row = bytes([0, 0x80 | width, 1, 0, 0])
    rle = row * height
    ods = (
        bytes.fromhex("0000 00 c0")
        + (len(rle) + 4).to_bytes(3, "big")
        + width.to_bytes(2, "big")
        + height.to_bytes(2, "big")
        + rle
    )
    return b"".join(segment(at, k, b) for k, b in ((0x16, pcs), (0x17, wds), (0x14, pds), (0x15, ods), (0x80, b"")))


def cleared(at, number):
    pcs = bytes.fromhex("07800438 10") + number.to_bytes(2, "big") + bytes.fromhex("00 00 00 00")
    wds = bytes.fromhex("01 00 0064 0064 0028 000a")
    return b"".join(segment(at, k, b) for k, b in ((0x16, pcs), (0x17, wds), (0x80, b"")))


@pytest.fixture
def sup(tmp_path):
    path = tmp_path / "subs.sup"
    path.write_bytes(shown(1, 0) + cleared(3, 1) + shown(5, 2) + cleared(6, 3))
    return str(path)


def answer(texts):
    def run_many(role, items, app, priority):
        assert role == "ocr" and app == "tubes"
        out = []
        for item in items:
            with Image.open(item["path"]) as page:
                count = page.height // 80  # each cue: 10 rows, two margins of 20, a gap of 30
            out.append(dict(lines=[dict(text=texts.pop(0), box=[0, n * 80 + 20, 40, 10]) for n in range(count)]))
        return out

    return run_many


def test_reads_the_cues_of_a_pgs_stream(sup, monkeypatch):
    found = subtitle_ocr.cues(sup, 0)
    assert [(round(a, 1), round(b, 1)) for a, b, _ in found] == [(1.0, 3.0), (5.0, 6.0)]
    assert found[0][2].getpixel((25, 25)) == 0 and found[0][2].getpixel((1, 1)) == 255
    monkeypatch.setattr(service, "run_many", answer(["|'m here", "l know"]))
    assert [t for _, _, t in subtitle_ocr.read(sup, 0)] == ["I'm here", "I know"]


def test_a_failed_page_fails_the_read(sup, monkeypatch):
    monkeypatch.setattr(service, "run_many", lambda *a: [service.JobFailed("no")])
    with pytest.raises(service.JobFailed):
        subtitle_ocr.read(sup, 0)


def test_dvd_colours_come_from_the_control_sequence():
    # size, control offset 4; one sequence: colours 0..3 = 0,1,2,3, contrast 0,15,15,15, end
    data = bytes.fromhex("000e 0004 0000 0004 03 3210 04 fff0 ff")
    colours = subtitle_ocr.dvd_colours(data, [(0, 0, 0), (255, 255, 255)] * 8)
    assert colours[0] == (0, 0) and colours[1] == (255, 255)


def test_choose_picture():
    def s(**kw):
        return dict(streamType=3, languageTag="en", codec="pgs", index=2) | kw

    plain, sdh = s(index=3), s(title="SDH")
    assert subtitles.choose_picture([s(forced=True), s(languageTag="fr"), s(key="/x"), sdh, plain]) == plain
    assert subtitles.choose_picture([s(codec="srt")]) is None


def test_the_queue_reads_picture_subtitles_once(monkeypatch):
    stream = dict(streamType=3, languageTag="en", codec="pgs", index=2)
    part = dict(key="/library/parts/1/file.mkv", Stream=[stream])
    monkeypatch.setattr(plex, "configured", lambda: True)
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[dict(Part=[part])]))
    monkeypatch.setattr(plex, "file_url", lambda key: "http://plex.test/file")
    monkeypatch.setattr(plex, "headers", lambda: "")
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "plex")
    monkeypatch.setattr(subtitle_queue, "plex_videos", lambda: ["plex-2", "plex-1"])
    read = []

    def reading(url, index, headers, priority):
        read.append(priority)
        if len(read) == 1:
            raise service.Unavailable("down")
        return [(1.0, 2.0, "a < b")]

    monkeypatch.setattr(subtitle_ocr, "read", reading)
    queue = subtitle_queue.Queue()
    assert queue.step() == "plex-2"  # fails: not marked done
    assert queue.step() == "plex-1"
    assert queue.step() is None and queue.tick() == subtitle_queue.IDLE_SECONDS
    assert subtitle_queue.done() == {"plex-1"} and read == ["low", "low"]
    with open(subtitles.file_path("plex-1", "en.vtt") or "", encoding="utf8") as f:
        assert "a &lt; b" in f.read()
    assert subtitles.needs_reading("plex-1") is False


def test_the_queue_lists_plex_videos():
    assert subtitle_queue.plex_videos() == []


def test_dvd_control_sequences_with_other_commands():
    # start, stop, forced; an area (0x05), field offsets (0x06), then an unknown command; a chain to a second sequence
    data = bytes.fromhex("0000 0004 0000 0019 00 01 02 05 000000000000 06 00000000 07 ff0000 0019 03 3210 04 fff0 ff")
    colours = subtitle_ocr.dvd_colours(data, [(0, 0, 0)])
    assert colours[1] == (255, 255)  # a colour the track's palette lacks is white
    assert subtitle_ocr._track_palette(b"size: 720x576\npalette: 000000, ffffff\n") == [(0, 0, 0), (255, 255, 255)]
    assert subtitle_ocr._track_palette(None) == []


def test_repeated_and_empty_cues(monkeypatch):
    picture = Image.new("L", (10, 10), 255)
    monkeypatch.setattr(subtitle_ocr, "cues", lambda *a: [(1, 2, picture), (2, 3, picture), (4, 5, picture)])
    monkeypatch.setattr(subtitle_ocr, "recognise", lambda *a: ["same", "same", ""])
    assert subtitle_ocr.read("x", 0) == [(1, 3, "same")]
    monkeypatch.setattr(subtitle_ocr, "cues", lambda *a: [])
    assert subtitle_ocr.read("x", 0) == []


def test_the_queue_waits_and_passes_over_what_needs_nothing(monkeypatch):
    monkeypatch.setattr(plex, "configured", lambda: False)
    queue = subtitle_queue.Queue()
    assert queue.step() is None
    monkeypatch.setattr(plex, "configured", lambda: True)
    monkeypatch.setattr(subtitle_queue, "plex_videos", lambda: ["plex-3", "plex-4"])

    def needs(vid):
        if vid == "plex-3":
            raise plex.PlexError("gone")
        return False

    monkeypatch.setattr(subtitles, "needs_reading", needs)
    assert [queue.step(), queue.step(), queue.step()] == ["plex-3", "plex-4", None]
    assert subtitle_queue.done() == {"plex-4"}
    assert queue.tick() == subtitle_queue.IDLE_SECONDS
    # being read for a viewer: left for later
    monkeypatch.setattr(subtitle_queue, "plex_videos", lambda: ["plex-9"])
    monkeypatch.setattr(subtitles, "needs_reading", lambda vid: True)
    subtitles._running.add("plex-9")
    assert queue.step() is None and "plex-9" not in subtitle_queue.done()
    queue.failed(RuntimeError("db away"))


def test_a_cue_nothing_clears_stays_a_few_seconds(tmp_path):
    path = tmp_path / "one.sup"
    path.write_bytes(shown(1, 0))
    assert [(round(a, 1), round(b, 1)) for a, b, _ in subtitle_ocr.cues(str(path), 0)] == [(1.0, 5.0)]


def test_a_speck_is_no_cue_and_a_text_track_needs_no_reading(tmp_path, monkeypatch):
    path = tmp_path / "speck.sup"
    path.write_bytes(shown(1, 0, width=1, height=1) + cleared(2, 1))
    assert subtitle_ocr.cues(str(path), 0) == []
    assert subtitle_ocr.read(str(path), 0) == []
    subtitle_ocr.pgs_colours(bytes([0x14, 0, 2, 0, 0, 0x80, 0, 0]), colours := {})
    assert colours == {}
    text = dict(streamType=3, languageTag="en", codec="srt", index=2)
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[dict(Part=[dict(Stream=[text])])]))
    assert subtitles.needs_reading("plex-3") is False
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[]))
    with pytest.raises(plex.PlexError):
        subtitles.needs_reading("plex-3")
