"""oak.py: a programme followed as a channel, its lessons' metadata and resources, and a play."""

import os
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from strata_python.files import write_json_atomic
from strata_python.http import Reply

from tubes import cache, catalogue, cli, db, episodes, fetcher, library, oak, subtitles
from tubes.server import app

CHANNEL = "oak-maths-primary-year-1"


def follow():
    catalogue.add("oak:maths-primary-year-1")
    return catalogue.sync_channel(CHANNEL)


def test_a_programme_is_a_channel_of_lessons_with_their_resources(fake_oak):
    assert follow()["added"] == 2  # the one with no video is left out
    v = library.video("oak-counting-to-ten", meta=True)
    assert v and (v["platform"], v["season"], v["episode"], v["series"]) == ("oak", 2, 1, "Numbers to 10")
    assert "Open Government Licence" in v["description"] and "Pictures by somebody" in v["description"]
    [about] = episodes.for_video("oak-counting-to-ten")
    facts = {f["field"]: f["values"] for f in about["sources"][0]["facts"]}
    assert facts["resources"][0] == dict(value="Worksheet", url="api/oak/file/oak-counting-to-ten/worksheet.pdf")
    assert "2 ✓" in facts["starter"][0]["value"] and "____" in facts["starter"][0]["value"]
    assert facts["exit"][0]["value"].endswith("• a\n   • b")
    assert oak.file("oak-counting-to-ten", "worksheet.pdf")
    assert oak.file("oak-counting-to-ten", "../x") is None


def test_a_later_sync_asks_only_for_new_lessons_and_hides_dropped_ones(fake_oak):
    follow()
    del fake_oak.lessons["one-more"]
    fake_oak.calls.clear()
    assert catalogue.sync_channel(CHANNEL)["added"] == 0
    assert not [c for c in fake_oak.calls if c.startswith("lessons/counting-to-ten/")]
    gone = library.video("oak-one-more", meta=True)
    assert gone and gone["gone"]


def test_the_video_is_copied_from_where_oak_points_and_has_its_subtitles(fake_oak, monkeypatch):
    follow()
    ran: list[list[str]] = []

    def pipeline(job, url, duration=None, command=None):
        ran.append([url])
        return "stopped here"

    monkeypatch.setattr(fetcher, "direct_pipeline", pipeline)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("ffmpeg"))
    fetcher.start("oak-counting-to-ten", background=False)
    assert ran[0][0].startswith("https://files.example.org/counting-to-ten/video")
    assert subtitles.fetch("oak-counting-to-ten")[0]["language"] == "en"


def test_long_slugs_keep_within_an_id_and_a_missing_key_is_said(monkeypatch):
    assert len(oak.video_id("a" * 120)) == 64 and oak.video_id("a" * 120) != oak.video_id("a" * 121)
    monkeypatch.delenv("OAK_API_KEY", raising=False)
    with pytest.raises(oak.OakError, match="OAK_API_KEY"):
        oak.programme("maths-primary-year-1")


def test_the_picture_and_length_are_read_with_ffmpeg(monkeypatch, tmp_path):
    ran: list[list[str]] = []

    def run(cmd, **kw):
        ran.append(cmd)
        if "ffprobe" in cmd[0]:
            return subprocess.CompletedProcess(cmd, 0, "600.5\n", "")
        with open(cmd[-1], "wb") as f:
            f.write(b"jpeg")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    (tmp_path / "d").mkdir()
    monkeypatch.setattr(oak, "folder", lambda vid: str(tmp_path / "d"))
    assert oak.look("https://files.example.org/v.mp4", "oak-x") == (600.5, True)
    assert ran[1][ran[1].index("-ss") + 1] == "60"

    def broken(cmd, **kw):
        raise OSError("no ffmpeg")

    monkeypatch.setattr(subprocess, "run", broken)
    assert oak.look("https://files.example.org/v.mp4", "oak-x") == (None, False)


def test_what_oak_refuses_is_said(fake_oak, monkeypatch):
    monkeypatch.setattr(oak.HTTP, "request", lambda method, url, **kw: Reply(url, 401))
    with pytest.raises(oak.OakError, match="401"):
        oak.programme("maths-primary-year-1")
    monkeypatch.setattr(oak.HTTP, "request", lambda method, url, **kw: Reply(url, 0, error="no network"))
    with pytest.raises(oak.OakError, match="no network"):
        oak.call("rate-limit")
    monkeypatch.setattr(oak.HTTP, "request", lambda method, url, **kw: Reply(url, 404))
    with pytest.raises(oak.OakError, match="no programme"):
        oak.programme("maths-primary-year-9")
    with pytest.raises(oak.OakError, match="not an Oak programme"):
        oak.programme("../x")
    monkeypatch.setattr(oak.REDIRECTS, "request", lambda method, url, **kw: Reply(url, 500))
    with pytest.raises(oak.OakError, match="500"):
        oak.location("counting-to-ten")


def test_a_play_oak_cannot_serve_fails_with_why(fake_oak, monkeypatch):
    follow()
    oak.forget_url("oak-counting-to-ten")
    monkeypatch.setattr(oak, "location", lambda slug, kind="video": None)
    fetcher.start("oak-counting-to-ten", background=False)
    assert "no longer gives" in cache.status("oak-counting-to-ten")["error"]


def test_the_server_serves_a_lessons_files(fake_oak):
    follow()
    client = TestClient(app.create_app())
    got = client.get("/api/oak/file/oak-counting-to-ten/worksheet.pdf")
    assert got.status_code == 200 and got.content.startswith(b"%PDF")
    assert "oak-counting-to-ten-worksheet.pdf" in got.headers["content-disposition"]
    assert client.get("/api/oak/file/oak-counting-to-ten/slideDeck.pptx").status_code == 404


def test_a_sync_oak_stops_keeps_what_it_has(fake_oak, monkeypatch):
    real = oak.lesson

    def limited(slug):
        if slug == "one-more":
            raise oak.OakError("Oak answered 429.")
        return real(slug)

    monkeypatch.setattr(oak, "lesson", limited)
    catalogue.add("oak:maths-primary-year-1")
    with pytest.raises(oak.OakError, match="429"):
        catalogue.sync_channel(CHANNEL)
    assert episodes.for_video("oak-counting-to-ten")
    monkeypatch.setattr(oak, "lesson", real)
    assert catalogue.sync_channel(CHANNEL)["added"] == 1


def test_a_fetch_that_cannot_start_or_is_not_a_lesson_says_so(fake_oak, monkeypatch):
    follow()

    def broken(*a, **k):
        raise OSError("no ffmpeg")

    monkeypatch.setattr(fetcher, "direct_pipeline", broken)
    fetcher.start("oak-counting-to-ten", background=False)
    assert "Could not start" in cache.status("oak-counting-to-ten")["error"]
    with db.connect() as con:
        con.execute("UPDATE videos SET source = NULL WHERE id = 'oak-one-more'")
    with pytest.raises(fetcher.FetchError, match="not an Oak lesson"):
        fetcher.start("oak-one-more", background=False)
    monkeypatch.setattr(oak, "held", lambda vid: None)
    assert subtitles.fetch("oak-counting-to-ten") == []


def test_shared_lessons_and_titles_are_told_apart(fake_oak, monkeypatch):
    fake_oak.lessons = {"counting-to-ten": "Counting", "one-more": "Counting"}
    real = oak.programme

    def twice(name):
        about = real(name)
        about["units"] = [about["units"][0], dict(about["units"][0], order=3)]
        return about

    monkeypatch.setattr(oak, "programme", twice)
    assert follow()["added"] == 2
    v = library.video("oak-one-more")
    assert v and v["title"] == "Counting (Numbers to 10)"


def test_a_channel_removed_during_a_sync_takes_no_videos(fake_oak, monkeypatch):
    catalogue.add("oak:maths-primary-year-1")
    real = oak.lesson

    def removed(slug):
        catalogue.remove(CHANNEL)
        return real(slug)

    monkeypatch.setattr(oak, "lesson", removed)
    with pytest.raises(catalogue.NotFound):
        catalogue.sync_channel(CHANNEL)
    assert library.video("oak-counting-to-ten") is None


def test_a_lesson_with_no_video_is_not_asked_again_for_a_week(fake_oak, monkeypatch):
    follow()
    fake_oak.calls.clear()
    catalogue.sync_channel(CHANNEL)
    assert not [c for c in fake_oak.calls if c.startswith("lessons/no-video/")]
    later = cache.utcnow() + oak.RECHECK
    monkeypatch.setattr(cache, "utcnow", lambda: later)
    catalogue.sync_channel(CHANNEL)
    assert [c for c in fake_oak.calls if c.startswith("lessons/no-video/")]


def test_every_lesson_can_be_fetched_ahead_and_pinned(fake_oak, monkeypatch, capsys):
    follow()

    def start(vid, title=None, channel=None, background=True, until=None):
        if vid == "oak-one-more":
            raise fetcher.FetchError("no room")
        cache.begin(vid, cache.stamp(), title, channel)
        return dict(state="ready" if vid == "oak-counting-to-ten" else "failed", error=None)

    monkeypatch.setattr(fetcher, "start", start)
    assert cli.main(["fetch", "oak"]) == 1
    assert "1 of 2" in capsys.readouterr().out
    assert [e["pinned"] for e in cache.entries(cache.utcnow()) if e["video_id"] == "oak-counting-to-ten"] == [True]


def test_a_play_asks_the_api_nothing_once_the_address_is_kept(fake_oak, monkeypatch):
    follow()
    monkeypatch.setattr(fetcher, "direct_pipeline", lambda *a, **k: "stopped here")
    fake_oak.calls.clear()
    fetcher.start("oak-counting-to-ten", background=False)
    assert not fake_oak.calls
    assert "video" not in (oak.held("oak-counting-to-ten") or {})  # it failed, so the address is asked again
    # a lesson kept before addresses were: asked once, then kept
    found = oak.held("oak-one-more")
    assert found
    del found["video"]
    write_json_atomic(os.path.join(oak.folder("oak-one-more"), "lesson.json"), found)
    got = {oak.video_url("oak-one-more", "one-more") for _ in range(2)}
    assert got == {"https://files.example.org/one-more/video.pdf?signed=1"}
    assert len(fake_oak.calls) == 1


def test_our_hourly_limit_leaves_the_rest_for_a_later_run(fake_oak, monkeypatch, capsys):
    catalogue.add("oak:maths-primary-year-1")
    (Path(oak.settings.data_dir()) / "oak" / "requests.json").unlink()
    # the programme (3) and one lesson (video, summary, quiz, assets, worksheet): the second lesson waits
    monkeypatch.setattr(oak, "PER_HOUR", 8)
    r = catalogue.sync_channel(CHANNEL)
    assert (r["added"], r["complete"]) == (1, False)
    assert episodes.for_video("oak-counting-to-ten")
    with pytest.raises(oak.Later):
        oak.call("rate-limit")
    monkeypatch.setattr(fetcher, "start", lambda *a, **k: dict(state="ready", error=None))
    assert cli.main(["fetch", "oak"]) == 0  # still within the hour: nothing more is asked
    later = cache.utcnow() + timedelta(hours=2)
    monkeypatch.setattr(cache, "utcnow", lambda: later)
    monkeypatch.setattr(oak, "PER_HOUR", 750)
    capsys.readouterr()
    assert cli.main(["fetch", "oak"]) == 0
    assert "2 of 2" in capsys.readouterr().out
    ch = library.channel(CHANNEL)
    assert ch and ch["complete"]
