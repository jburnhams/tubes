import json
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from tubes import iplayer, plex, subtitles, ytdlp
from tubes.server.app import create_app


@pytest.fixture(autouse=True)
def nothing_remembered():
    """What failed or is running is kept in the module, by video id, which tests share."""
    subtitles._failed.clear()
    subtitles._running.clear()


TTML = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling">
<head><styling><style xml:id="W" tts:color="#ffffffff"/><style xml:id="Y" tts:color="#ffff00ff"/></styling></head>
<body><div>
<p begin="00:00:01.500" end="00:00:03.000"><span style="W">Fish &amp; chips</span><br/><span style="Y">&lt;ahoy&gt;</span></p>
<p begin="4s" end="5s">  plain   words </p>
<p begin="nonsense" end="5s">dropped</p>
</div></body></tt>"""


def test_ttml_keeps_speaker_colours_and_escapes():
    assert subtitles.from_ttml(TTML) == (
        "WEBVTT\n\n00:00:01.500 --> 00:00:03.000\nFish &amp; chips\n<c.yellow>&lt;ahoy&gt;</c>\n"
        "\n00:00:04.000 --> 00:00:05.000\nplain words\n"
    )


def events(*items):
    return json.dumps(dict(events=[dict(tStartMs=a, dDurationMs=d, segs=[dict(utf8=t)]) for a, d, t in items]))


def test_json3_automatic_captions_do_not_overlap():
    text = events((0, 4000, "one"), (1000, 100, "\n"), (2000, 4000, "two"))
    assert "00:00:00.000 --> 00:00:02.000\none" in subtitles.from_json3(text, automatic=True)
    assert "00:00:00.000 --> 00:00:04.000\none" in subtitles.from_json3(text)


def test_choose_youtube_takes_the_uploaders_then_one_automatic():
    info = dict(subtitles={"en-US": [], "en-GB": [], "fr": []}, automatic_captions={"en": [], "en-orig": []})
    assert subtitles.choose_youtube(info) == [("en-GB", False), ("en-US", False), ("en-orig", True)]
    assert subtitles.choose_youtube(dict(automatic_captions={"en": []})) == [("en", True)]
    assert subtitles.choose_youtube(dict(subtitles={"en": []}, automatic_captions={"en": []})) == [("en", False)]
    assert subtitles.choose_youtube(dict(subtitles={"de": []})) == []


def test_choose_plex_english_text_not_forced():
    def s(**kw):
        return dict(streamType=3, languageTag="en", codec="srt", index=1) | kw

    best, sdh = s(index=4), s(title="SDH")
    streams = [s(forced=True), s(codec="pgs"), s(languageTag="fr"), sdh, best]
    assert subtitles.choose_plex(streams) == [best, sdh]
    beside = s(key="/library/streams/9", index=None)
    assert subtitles.choose_plex([*streams, beside]) == [beside, best, sdh]
    assert subtitles.choose_plex([s(codec="vobsub")]) == []


def test_tracks_are_labelled_apart():
    got = subtitles._numbered([(subtitles._label("en"), "a"), (subtitles._label("en-US"), "b"), ("English", "c")])
    assert [(f, label) for f, label, _ in got] == [
        ("en.vtt", "English"),
        ("en-2.vtt", "English (American)"),
        ("en-3.vtt", "English 2"),
    ]


def settle(video_id):
    for _ in range(200):
        got = subtitles.status(video_id, start=False)
        if got["state"] != "fetching":
            return got
        time.sleep(0.01)
    raise AssertionError("still fetching")


def test_status_fetches_once_and_keeps_the_answer(monkeypatch):
    asked = []
    monkeypatch.setattr(iplayer, "captions", lambda pid: asked.append(pid) or TTML)
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "iplayer")
    assert subtitles.status("m0000001")["state"] == "fetching"
    assert settle("m0000001")["tracks"] == [dict(file="en.vtt", language="en", label="English")]
    assert subtitles.status("m0000001")["state"] == "ready"
    assert asked == ["m0000001"]
    assert subtitles.file_path("m0000001", "en.vtt")
    assert subtitles.file_path("m0000001", "index.json") is None


def test_a_video_with_none_is_recorded_and_a_failure_is_not(monkeypatch):
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "iplayer")
    monkeypatch.setattr(iplayer, "captions", lambda pid: None)
    assert subtitles.fetch("m0000002") == []
    assert subtitles.status("m0000002") == dict(state="ready", tracks=[])

    def down(pid):
        raise iplayer.IplayerError("down")

    monkeypatch.setattr(iplayer, "captions", down)
    subtitles.status("m0000003")
    assert settle("m0000003")["state"] == "failed"


def test_youtube_writes_the_chosen_track(monkeypatch):
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "youtube")
    monkeypatch.setattr(ytdlp, "probe", lambda url, **kw: dict(automatic_captions={"en": []}))

    def run(cmd, **kw):
        out = cmd[cmd.index("-o") + 1]
        with open(f"{out}.en.json3", "w", encoding="utf8") as f:
            f.write(events((0, 1000, "hello")))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert subtitles.fetch("abcdefghijk")[0] == dict(file="en.vtt", language="en", label="English (automatic)")


def test_plex_downloads_a_file_beside_the_video(monkeypatch):
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "plex")
    stream = dict(streamType=3, languageCode="eng", codec="srt", key="/library/streams/7")
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[dict(Part=[dict(Stream=[stream])])]))
    monkeypatch.setattr(plex, "download", lambda key: b"1\n00:00:01,000 --> 00:00:02,000\ncaf\xe9\n")

    def run(cmd, **kw):
        with open(cmd[cmd.index("-i") + 1], encoding="utf8") as f:
            text = f.read()
        with open(cmd[-1], "w", encoding="utf8") as f:
            f.write("WEBVTT\n\n00:01.000 --> 00:02.000\n{\\an8}<font color=red>" + text.splitlines()[-1] + "</font>\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    subtitles.fetch("plex-5")
    with open(subtitles.file_path("plex-5", "en.vtt") or "", encoding="utf8") as f:
        assert f.read().endswith("\ncafé\n")


def test_routes(monkeypatch):
    from library import seed

    monkeypatch.setattr(iplayer, "captions", lambda pid: TTML)
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "iplayer")
    seed()
    client = TestClient(create_app())
    assert client.get("/api/videos/nothing/subtitles").status_code == 404
    video = "aaaaaaaaaaa"
    subtitles.fetch(video)
    assert client.get(f"/api/videos/{video}/subtitles").json()["tracks"][0]["file"] == "en.vtt"
    got = client.get(f"/api/videos/{video}/subtitles/en.vtt")
    assert got.headers["content-type"].startswith("text/vtt") and got.text.startswith("WEBVTT")
    assert client.get(f"/api/videos/{video}/subtitles/en-2.vtt").status_code == 404


def test_iplayer_captions_are_read_from_the_mediaselector(fake_iplayer, monkeypatch):
    fake_iplayer.programme("b0000001", "Harbour Lights", episodes=1)
    pid = fake_iplayer.order["b0000001"][0]
    links = [dict(href="https://cdn.test/a"), dict(href="https://cdn.test/b")]
    answer = dict(media=[dict(kind="captions", connection=links)])
    monkeypatch.setattr(iplayer, "selection", lambda v: answer)
    get, up = iplayer._get, {"https://cdn.test/b"}

    def fetch(url, **kw):
        if "cdn.test" not in url:
            return get(url, **kw)
        if url not in up:
            raise iplayer.IplayerError("down")
        return TTML.encode()

    monkeypatch.setattr(iplayer, "_get", fetch)
    assert iplayer.captions(pid) == TTML  # the first CDN fails, the second answers
    up.clear()
    with pytest.raises(iplayer.IplayerError, match="down"):
        iplayer.captions(pid)
    answer["media"] = []
    assert iplayer.captions(pid) is None
    with pytest.raises(iplayer.IplayerError, match="no longer offers"):
        iplayer.captions("m0000999")


def test_plex_takes_a_stream_out_of_the_file(monkeypatch):
    monkeypatch.setenv("PLEX_URL", "http://plex.test")
    monkeypatch.setenv("PLEX_TOKEN", "t")
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "plex")
    part = dict(key="/library/parts/1/2/file.mkv", Stream=[dict(streamType=3, languageTag="en", codec="srt", index=2)])
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[dict(Part=[part])]))
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        with open(cmd[-1], "w", encoding="utf8") as f:
            f.write("WEBVTT\n\n00:01.000 --> 00:02.000\nhi\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert subtitles.fetch("plex-6")
    assert "0:2" in ran[0] and "-headers" in ran[0]
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no"))
    with pytest.raises(plex.PlexError):
        subtitles.fetch("plex-6")
    monkeypatch.setattr(plex, "item", lambda key: None)
    with pytest.raises(plex.PlexError):
        subtitles.fetch("plex-6")


def test_sources_with_nothing_english(monkeypatch):
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "youtube")
    monkeypatch.setattr(ytdlp, "probe", lambda url, **kw: {})
    assert subtitles.fetch("abcdefghijk") == []
    monkeypatch.setattr(ytdlp, "probe", lambda url, **kw: dict(subtitles={"en": []}))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "ERROR: no"))
    with pytest.raises(ytdlp.YtdlpError):
        subtitles.fetch("abcdefghijk")


def test_download_takes_only_stream_keys(monkeypatch):
    monkeypatch.setattr(plex, "_get", lambda key, **kw: b"x")
    assert plex.download("/library/streams/3") == b"x"
    with pytest.raises(plex.PlexError):
        plex.download("/library/parts/1")


def test_odd_input_is_left_out(monkeypatch):
    assert subtitles._seconds(None) is None
    assert subtitles._seconds("2.5s") == 2.5
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "plex")
    monkeypatch.setattr(plex, "item", lambda key: dict(Media=[dict(Part=[dict(Stream=[])])]))
    assert subtitles.fetch("plex-7") == []
    assert subtitles.status("plex-8", start=False) == dict(state="ready", tracks=[])


def test_english_variants_are_taken_in_order():
    manual = dict(subtitles={"en-IN": [], "en-US": [], "en": [], "en-uYU-mmqFLq8": []})
    assert [k for k, _ in subtitles.choose_youtube(manual)] == ["en", "en-US", "en-IN", "en-uYU-mmqFLq8"]
    us = dict(streamType=3, languageTag="en-US", codec="srt", key="/library/streams/1")
    gb = dict(streamType=3, languageTag="en-GB", codec="srt", index=3)
    assert subtitles.choose_plex([us, gb]) == [gb, us]


def test_prefetch_fetches_subtitles_ahead(monkeypatch):
    from library import seed

    from tubes import prefetch

    seed()
    asked = []
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "iplayer")
    monkeypatch.setattr(iplayer, "captions", lambda pid: asked.append(pid) or TTML)
    ahead = prefetch.Prefetcher(clock=lambda: 1000.0)
    monkeypatch.setattr(ahead, "candidates", lambda: ["nothing", "aaaaaaaaaaa"])
    assert ahead.subtitles_step(1000.0) == "aaaaaaaaaaa"
    assert asked == ["aaaaaaaaaaa"] and ahead.count == 1
    assert ahead.subtitles_step(1000.0) == "none"
    assert subtitles.warm("aaaaaaaaaaa") is None and len(asked) == 1

    def slow(pid):
        raise iplayer.IplayerError("429 too many requests")

    monkeypatch.setattr(iplayer, "captions", slow)
    ahead.subtitle("bbbbbbbbbbb", 1000.0)
    assert ahead.paused_until == 1000.0 + prefetch.PAUSE_SECONDS
    live = dict(live="live", gone=False, platform="youtube")
    monkeypatch.setattr(prefetch.library, "video", lambda v: live)
    later = 1000.0 + prefetch.PAUSE_SECONDS * 48
    assert ahead.subtitles_step(later) == "none"  # a live stream is left alone
    monkeypatch.setattr(prefetch.library, "video", lambda v: dict(live, live=None))
    monkeypatch.setattr(subtitles, "wanted", lambda v: True)
    monkeypatch.setattr(subtitles, "_running", {"nothing"})
    assert subtitles.warm("nothing") is None  # already being fetched
    before = ahead.count
    monkeypatch.setattr(subtitles, "warm", lambda v: None)
    assert ahead.subtitles_step(later) == "nothing" and ahead.count == before + 1


def test_a_tick_with_no_start_due_fetches_subtitles(monkeypatch):
    from tubes import prefetch

    ahead = prefetch.Prefetcher(clock=lambda: 1000.0)
    monkeypatch.setattr(ahead, "step", lambda: "none")
    monkeypatch.setattr(ahead, "subtitles_step", lambda now: "aaaaaaaaaaa")
    assert ahead.tick() == prefetch.GAP_SECONDS


@pytest.mark.parametrize("start", [False, True])
def test_a_fetch_that_ends_as_the_status_is_asked_is_not_read_as_having_none(monkeypatch, start):
    monkeypatch.setattr(subtitles.fetcher, "platform", lambda v: "iplayer")
    monkeypatch.setattr(iplayer, "captions", lambda pid: TTML)
    lock = threading.Lock()

    class EndsFirst:
        """The lock, with a fetch finishing just before it is first taken."""

        done = False

        def __enter__(self):
            if not self.done:
                self.done = True
                subtitles.fetch("m0000004")
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    monkeypatch.setattr(subtitles, "_lock", EndsFirst())
    got = subtitles.status("m0000004", start=start)
    assert got["state"] == "ready" and [t["file"] for t in got["tracks"]] == ["en.vtt"]
