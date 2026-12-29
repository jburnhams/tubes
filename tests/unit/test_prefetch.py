"""prefetch.py: how much of a start is prefetched, which videos and when, and going easy on YouTube."""

import datetime
import threading
import time

import pytest
from library import seed

from tubes import cache, fetcher, library, prefetch, segments, settings

DAY = 1_763_000_000.0  # a fixed clock, mid-day


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    monkeypatch.setattr(fetcher, "_running", {})
    monkeypatch.setattr(
        segments, "for_video", lambda vid: dict(segments=[], categories=segments.categories(), error=None)
    )


def found(*segs):
    return lambda vid: dict(
        segments=[dict(category=c, start=s, end=e, action=a) for c, s, e, a in segs],
        categories=segments.categories(),
        error=None,
    )


def test_length_adds_the_parts_the_player_skips_at_the_start(monkeypatch):
    assert prefetch.length("aaaaaaaaaaa") == 20.0
    settings.save(dict(skip_hook="off", skip_intro="ask", skip_sponsor="auto"))
    monkeypatch.setattr(
        segments,
        "for_video",
        found(("intro", 0.5, 12.0, "skip"), ("sponsor", 12.5, 40.0, "skip"), ("sponsor", 90.0, 120.0, "skip")),
    )
    assert prefetch.length("aaaaaaaaaaa") == 60.0  # intro then sponsor; the later one does not count
    monkeypatch.setattr(segments, "for_video", found(("hook", 0.0, 30.0, "skip"), ("sponsor", 0.0, 10.0, "mute")))
    assert prefetch.length("aaaaaaaaaaa") == 20.0  # hooks are not skipped here; a mute is not a skip
    monkeypatch.setattr(segments, "for_video", found(("intro", 0.0, 900.0, "skip")))
    assert prefetch.length("aaaaaaaaaaa") == prefetch.MAX_SECONDS

    def broken(vid):
        raise RuntimeError("no database")

    monkeypatch.setattr(segments, "for_video", broken)
    settings.save(dict(prefetch_seconds=12))
    assert prefetch.length("aaaaaaaaaaa") == 12.0


def runs(monkeypatch, answer=None):
    """Record prefetches instead of fetching: each one's (id, until), answered with `answer(id)` (a ready-made status)."""
    done = []

    def start(vid, title=None, channel=None, background=True, until=None):
        assert background is False
        done.append((vid, until))
        if answer:
            return answer(vid)
        cache.begin(vid, cache.stamp(), title, channel)
        return dict(cache.status(vid), state="partial", seconds=20.0)

    monkeypatch.setattr(fetcher, "start", start)
    return done


def test_home_first_then_nothing_twice(monkeypatch):
    seed()
    done = runs(monkeypatch)
    p = prefetch.Prefetcher(clock=lambda: DAY)
    for _ in range(4):
        assert p.step() not in ("none", "off")
    assert [v for v, _ in done] == ["aaaaaaaaaaa", "ccccccccccc", "bbbbbbbbbbb", "ddddddddddd"] and {
        u for _, u in done
    } == {20.0}
    assert p.step() == "none"
    s = p.state()
    assert (
        s["today"] == 4
        and s["enabled"] is True
        and s["last"]["video_id"] == "ddddddddddd"
        and s["last"]["state"] == "partial"
        and s["paused_until"] is None
    )


def test_the_top_of_the_recommended_order_is_fetched_best_first(monkeypatch):
    seed()
    done = runs(monkeypatch)
    p = prefetch.Prefetcher(clock=lambda: DAY)
    top = [v["id"] for v in library.videos(limit=prefetch.TOP, sort=library.RECOMMENDED)["videos"]]
    assert p.candidates() == top
    for _ in top:
        p.step()
    assert [v for v, _ in done] == top


def test_a_watched_channels_videos_move_up_and_nothing_offered_elsewhere_is_asked_for(monkeypatch):
    seed()
    runs(monkeypatch)
    p = prefetch.Prefetcher(clock=lambda: DAY)
    before = p.candidates()
    from tubes import db, recommended

    with db.connect() as con:
        channel = con.execute("SELECT channel_id FROM videos WHERE id = ?", (before[-1],)).scalar_one()
        con.execute(
            "INSERT INTO plays (video_id, at, outcome) VALUES (?, ?, 'full')",
            (
                before[-1],
                (datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1)).isoformat(timespec="seconds"),
            ),
        )
    recommended.reset()
    after = p.candidates()
    assert after != before and set(after) == set(before)
    assert library.videos(channel_id=channel, limit=1)["videos"][0]["id"] in after[:2]


def test_videos_that_cannot_or_need_not_be_prefetched_are_passed_over(monkeypatch):
    seed()
    runs(monkeypatch)
    p = prefetch.Prefetcher(clock=lambda: DAY)
    from tubes import db

    with db.connect() as con:
        con.execute("UPDATE videos SET platform = 'elsewhere' WHERE id = 'aaaaaaaaaaa'")
        con.execute("UPDATE videos SET live = 'upcoming' WHERE id = 'bbbbbbbbbbb'")
    cache.begin("ccccccccccc", cache.stamp())  # already has a copy
    assert p.step() not in ("none", "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc") and p.step() == "none"


def test_it_waits_while_a_play_is_fetched_and_stops_at_the_days_limit(monkeypatch):
    seed()
    done = runs(monkeypatch)
    t = [DAY]
    p = prefetch.Prefetcher(clock=lambda: t[0])
    fetcher._running["eeeeeeeeeee"] = fetcher.Job("eeeeeeeeeee")
    assert p.step() == "busy"
    del fetcher._running["eeeeeeeeeee"]
    settings.save(dict(prefetch_per_day=2))
    assert p.step() == "aaaaaaaaaaa" and p.step() == "ccccccccccc" and p.step() == "limit"
    t[0] += 86400
    assert p.step() == "bbbbbbbbbbb"
    settings.save(dict(prefetch_seconds=0))
    assert p.step() == "off" and p.state()["enabled"] is False and len(done) == 3


def test_a_failure_is_forgotten_and_tried_again_a_day_later_and_a_slow_down_pauses(monkeypatch):
    seed()
    t = [DAY]
    p = prefetch.Prefetcher(clock=lambda: t[0])

    def failing(vid):
        cache.begin(vid, cache.stamp())
        cache.finish(vid, cache.stamp(), "Sign in to confirm you’re not a bot")
        return cache.status(vid)

    done = runs(monkeypatch, failing)
    assert p.step() == "aaaaaaaaaaa" and cache.entry("aaaaaaaaaaa") is None
    assert p.step() == "paused" and p.state()["paused_until"] is not None
    t[0] += prefetch.PAUSE_SECONDS + 1
    assert p.step() == "ccccccccccc"

    def gone(vid):
        cache.begin(vid, cache.stamp())
        cache.finish(vid, cache.stamp(), "Video unavailable. This video has been removed by the uploader")
        return cache.status(vid)

    runs(monkeypatch, gone)
    t[0] += prefetch.PAUSE_SECONDS + 1
    assert p.step() == "bbbbbbbbbbb" and cache.entry("bbbbbbbbbbb")["state"] == "failed"  # kept: the player says why
    t[0] += prefetch.RETRY_HOURS * 3600 - 2 * prefetch.PAUSE_SECONDS

    def refused(vid):
        raise fetcher.FetchError("Fetching needs Linux or macOS.")

    monkeypatch.setattr(fetcher, "start", lambda vid, *a, **kw: refused(vid))
    assert p.step() == "aaaaaaaaaaa" and p.last["error"] == "Fetching needs Linux or macOS." and len(done) == 2


def test_the_thread_runs_steps_until_stopped(monkeypatch, capsys):
    """An error is logged and waits as long as a pause, never ending the loop; each step's answer sets the next wait; a poke cuts it short."""
    p = prefetch.Prefetcher()
    calls = []
    third = threading.Event()

    def step():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the database went away")
        if len(calls) == 3:
            third.set()
        return "none"

    monkeypatch.setattr(p, "step", step)
    monkeypatch.setattr(prefetch, "WAITS", dict(none=3600))
    p.ticker.every_s = 0
    p.start()
    deadline = time.time() + 10
    while len(calls) < 2 and time.time() < deadline:
        time.sleep(0.01)
    assert len(calls) == 2 and "prefetch failed: the database went away" in capsys.readouterr().err
    p.ticker.poke()
    assert third.wait(10)  # the hour's wait is cut short by a poke
    p.stop()
    assert not p.ticker.running


def test_a_recommended_order_that_cannot_be_read_leaves_nothing_to_fetch(monkeypatch):
    def broken(**kw):
        raise RuntimeError("no database")

    monkeypatch.setattr(library, "videos", broken)
    assert prefetch.Prefetcher().candidates() == []


def test_page_needs_to_be_reloaded_pauses_prefetching(monkeypatch):
    seed()
    t = [DAY]
    p = prefetch.Prefetcher(clock=lambda: t[0])

    def reload_err(vid):
        cache.begin(vid, cache.stamp())
        cache.finish(vid, cache.stamp(), "[youtube] aaaaaaaaaaa: The page needs to be reloaded.")
        return cache.status(vid)

    runs(monkeypatch, reload_err)
    assert p.step() == "aaaaaaaaaaa" and p.step() == "paused" and p.state()["paused_until"] is not None


def test_homes_similar_list_is_warmed_turn_about_with_the_recommended_top(monkeypatch):
    seed()
    top = [v["id"] for v in library.videos(limit=prefetch.TOP, sort=library.RECOMMENDED)["videos"]]
    near = list(reversed(top))[:2]
    monkeypatch.setattr(prefetch.upnext, "stored", lambda *a, **k: [dict(id=i) for i in near])
    got = prefetch.Prefetcher().candidates()
    assert got[0] == near[0] and got[1] == top[0]
    assert sorted(got) == sorted(top)


def test_the_up_next_beside_what_is_playing_is_fetched_first(monkeypatch):
    seed()
    done = runs(monkeypatch)
    p = prefetch.Prefetcher(clock=lambda: DAY)
    other, last = p.candidates()[-2:]
    settings.save(dict(prefetch_up_next=2))
    p.offered("one", [last, other, "ignored"])
    assert p.beside() == []  # a page only looked at
    p.play("one")
    p.offered("two", ["elsewhere"])  # a slow answer for a page since left
    assert p.candidates()[:2] == [last, other] and "elsewhere" not in p.candidates()
    p.step()
    assert [v for v, _ in done] == [last]
    settings.save(dict(prefetch_up_next=0))
    assert p.beside() == []
    for n in range(prefetch.LISTS):
        p.offered(str(n), [])
    assert "one" not in p.lists


def test_a_new_up_next_cuts_a_long_wait_short_but_not_the_gap(monkeypatch):
    p = prefetch.Prefetcher()
    poked = []
    monkeypatch.setattr(p.ticker, "poke", lambda: poked.append(1))
    for due in (None, time.time() + prefetch.GAP_SECONDS, time.time() + 300):
        p.ticker.next_at = due
        p.play("one")
    assert len(poked) == 1


def test_up_next_is_still_fetched_when_the_recommended_order_cannot_be_read(monkeypatch):
    def broken(**kw):
        raise RuntimeError("no database")

    monkeypatch.setattr(library, "videos", broken)
    p = prefetch.Prefetcher()
    p.offered("one", ["a"])
    p.play("one")
    assert p.candidates() == ["a"]
