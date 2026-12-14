"""Up next picked by the shared recommender: what the score is made of, that the same videos do not come round, what is logged, and the way back to a random pick."""

import datetime
from collections import Counter

import pytest
from library import CHANNELS, seed, video

from tubes import db, settings, upnext
from tubes.models import RECOMMEND

NOW = "2026-02-01T12:00:00+00:00"


def library(big: int = 12, small: int = 3):
    """A big channel and a small one, `big` and `small` videos each, the small one's newer."""
    chans = [dict(CHANNELS[0], id="UC" + "b" * 22, title="Big"), dict(CHANNELS[1], id="UC" + "s" * 22, title="Small")]
    vids = [
        dict(
            video(f"big{i:08d}", 0),
            channel_id=chans[0]["id"],
            published=(datetime.date(2025, 1, 1) + datetime.timedelta(days=i)).isoformat() + "T00:00:00Z",
        )
        for i in range(big)
    ]
    vids += [
        dict(
            video(f"sml{i:08d}", 1),
            channel_id=chans[1]["id"],
            published=(datetime.date(2026, 1, 1) + datetime.timedelta(days=i)).isoformat() + "T00:00:00Z",
        )
        for i in range(small)
    ]
    seed(channels=chans, videos=vids)
    return chans, vids


def play(video_id: str, outcome: str, at: str = "2026-01-30T12:00:00+00:00") -> None:
    with db.connect() as con:
        con.execute("INSERT INTO plays (video_id, at, outcome) VALUES (?, ?, ?)", (video_id, at, outcome))


def test_a_list_is_distinct_videos_and_every_pick_is_logged() -> None:
    library()
    got = upnext.pick(8, now=NOW)
    ids = [v["id"] for v in got]
    assert len(ids) == len(set(ids)) == 8
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    (d,) = log.decisions()
    assert (d.surface, d.mode, d.size, d.preset.version) == ("up_next", "sample", 8, "upnext@1")
    assert [o.activity for o in d.offered] == ids
    assert len(d.candidates) == 15
    assert [e.activity for e in log.events(d.id)] == ids
    assert {e.name for e in log.events(d.id)} == {"offered"}


def test_a_channel_that_has_been_watched_and_what_is_new_score_higher() -> None:
    chans, vids = library()
    now = upnext._time(NOW)
    play("big00000000", "full")
    play("big00000001", "partial")
    liked = upnext.affinity(now)
    assert liked == {chans[0]["id"]: 1.0}
    assert upnext.finished() == {"big00000000"}
    acts = {a.id: a for a in upnext.activities(vids, now, upnext.DecisionLog(db.engine(), RECOMMEND))}
    assert acts["big00000000"].desirability < acts["big00000002"].desirability  # seen vs unseen, same channel
    assert acts["sml00000000"].features["fresh"] > acts["big00000002"].features["fresh"]
    assert acts["big00000002"].features["affinity"] == 1.0 and acts["sml00000000"].features["affinity"] == 0.0


def test_what_was_offered_lately_gives_way_and_one_channel_does_not_fill_the_list() -> None:
    library(big=40, small=6)
    firsts: Counter[str] = Counter()
    channels: Counter[str] = Counter()
    for i in range(25):
        got = upnext.pick(6, now=f"2026-02-01T12:{i:02d}:00+00:00")
        firsts[got[0]["id"]] += 1
        channels.update(v["channel_id"] for v in got)
    assert len(firsts) > 5  # not the same first video each time
    assert channels["UC" + "s" * 22] >= 25  # the small channel is in lists though it has fewer videos
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    seen = upnext.shown_lately(log, upnext._time("2026-02-01T13:00:00+00:00"))
    assert max(seen.values()) > 0.0 and len(seen) > 40


def test_a_popular_video_offered_just_now_is_offered_less_than_one_not_offered() -> None:
    library(big=6, small=0)
    play("big00000000", "partial")
    shows = Counter()
    for i in range(60):
        got = upnext.pick(1, now=f"2026-02-01T12:{i:02d}:00+00:00")
        shows[got[0]["id"]] += 1
    assert len(shows) > 3  # six videos, and the one the channel's best is not shown every time


def test_a_play_soon_after_an_offer_is_noted_on_the_decision_that_offered_it(monkeypatch) -> None:
    from tubes import viewing

    library()
    got = upnext.pick(6, now="2026-02-01T12:00:00+00:00")
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    (d,) = log.decisions()
    first = got[0]["id"]
    p = viewing.start(first, now="2026-02-01T12:30:00+00:00", source="up_next", rank=0)
    (e,) = [e for e in log.events(d.id) if e.name == "played"]
    assert (e.activity, e.decision) == (first, d.id)
    assert viewing.start("not-offered", now="2026-02-01T12:31:00+00:00")["play_id"] != p["play_id"]
    assert len([e for e in log.events() if e.name == "played"]) == 1  # nothing offered it
    viewing.start(first, now="2026-02-03T12:00:00+00:00")  # two days on: no longer what the offer led to
    assert len([e for e in log.events() if e.name == "played"]) == 1
    monkeypatch.setattr(upnext, "DecisionLog", lambda *a: (_ for _ in ()).throw(RuntimeError("log down")))
    assert viewing.start(first, now="2026-02-01T12:40:00+00:00")["play_id"]  # a play starts whatever the log does


def test_old_decisions_are_pruned() -> None:
    library()
    upnext.pick(3, now="2026-01-01T00:00:00+00:00")
    upnext.pick(3, now="2026-03-01T00:00:00+00:00")
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    got = log.decisions()
    assert len(got) == 1 and datetime.datetime.fromtimestamp(got[0].at, datetime.UTC).month == 3
    assert {e.decision for e in log.events()} == {got[0].id}


def test_a_missing_or_unreadable_date_counts_as_old() -> None:
    now = upnext._time(NOW)
    assert upnext._age_days(None, now) == upnext._age_days("not a date", now) == upnext.FRESH_DAYS * 4
    assert upnext._age_days("2026-01-31T12:00:00Z", now) == pytest.approx(1.0)
    assert upnext._age_days("2027-01-01T00:00:00Z", now) == 0.0  # not yet: as new as can be


def test_an_empty_library_offers_nothing_and_logs_nothing() -> None:
    assert upnext.pick(5, now=NOW) == []
    assert upnext.DecisionLog(db.engine(), RECOMMEND).decisions() == []


def test_with_the_setting_off_or_on_a_failure_it_is_the_random_pick(monkeypatch, caplog) -> None:
    library()
    monkeypatch.setenv("TUBES_UP_NEXT_ENGINE", "false")
    assert len(upnext.suggested(4, now=NOW)) == 4
    assert upnext.DecisionLog(db.engine(), RECOMMEND).decisions() == []
    monkeypatch.setenv("TUBES_UP_NEXT_ENGINE", "true")

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(upnext, "pick", broken)
    assert len(upnext.suggested(4, now=NOW)) == 4
    assert "picking failed" in caplog.text
    assert settings.get("up_next_engine") == "true"


def test_one_channels_page_offers_only_its_videos() -> None:
    chans, _ = library()
    got = upnext.suggested(5, chans[1]["id"], now=NOW)
    assert {v["channel_id"] for v in got} == {chans[1]["id"]} and len(got) == 3
