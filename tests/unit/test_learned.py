"""Learned weights: the features, the fit against the hand rule, what is stored and read back, and the day's fit starting once."""

import datetime

import numpy as np
import pytest
from library import CHANNELS, seed, video

from tubes import db, learned, recommended, upnext

NOW = datetime.datetime(2026, 2, 1, 12, tzinfo=datetime.UTC)
T = NOW.timestamp()


def world(n: int = 160, plays: int = 90):
    """A library of `n` videos of two channels, those of the first tagged `franchise: pups`, the second's `topic: stars`; and `plays` plays, over
    the weeks before NOW, of the first channel's videos only (so a fit can learn that the franchise predicts a play)."""
    vids = [
        video(
            f"v{i:010d}",
            i % 2,
            (datetime.date(2025, 12, 1) + datetime.timedelta(days=i % 60)).isoformat() + "T00:00:00Z",
            duration=600 + (i % 7) * 60,
        )
        for i in range(n)
    ]
    seed(videos=vids)
    with db.connect() as con:
        for v in vids:
            t, k = ("franchise", "pups") if v["channel_id"] == CHANNELS[0]["id"] else ("topic", "stars")
            con.execute(
                "INSERT INTO item_tags (owner, owner_id, type, key, source) VALUES ('video', ?, ?, ?, 'person')",
                (v["id"], t, k),
            )
        first = [v for v in vids if v["channel_id"] == CHANNELS[0]["id"]]
        for j in range(plays):
            when = NOW - datetime.timedelta(days=40) + datetime.timedelta(hours=j * 10)
            con.execute(
                "INSERT INTO plays (video_id, at, outcome, watched, length) VALUES (?, ?, 'full', 500, 600)",
                (first[j % len(first)]["id"], when.isoformat(timespec="seconds")),
            )
    return vids


def test_the_matrix_is_the_features_of_each_row():
    vids = world()
    h = learned.History()
    h.add(T - 86400, CHANNELS[0]["id"], [("franchise", "pups")], 1.0, True, vids[0]["id"])
    a = h.at(T)
    tags = {vids[2]["id"]: [("franchise", "pups")], vids[3]["id"]: [("topic", "stars")]}
    rows = [dict(v, language="en", views=10) for v in vids[:6]]
    x = learned.matrix(rows, T, a, tags)
    for i, r in enumerate(rows):
        assert x[i] == pytest.approx(learned.features(r, T, a, tags.get(r["id"], ())))
    assert x[2, learned.INDEX["tag1_14"]] == 1.0 and x[3, learned.INDEX["tag1_14"]] == 0.0
    assert (
        x[0, learned.INDEX["unseen"]] == 0.0 and x[1, learned.INDEX["unseen"]] == 1.0
    )  # the first was played to the end


def test_recent_plays_count_more_at_the_short_scale():
    h = learned.History()
    h.add(T - 40 * 86400, "old", [], 1.0, False, "a")
    h.add(T - 1 * 86400, "new", [], 1.0, False, "b")
    a = h.at(T)
    assert a.chan[0]["new"] == 1.0 and a.chan[0]["old"] < 0.01  # 4 days: the old one has faded
    assert a.chan[2]["old"] > 0.5  # 60 days: it has not
    assert a.recent == {"old", "new"}


def test_an_unreadable_date_counts_as_old_in_the_matrix_too():
    vids = world(n=4, plays=0)
    rows = [dict(v, published="not a date", language=None, views=None) for v in vids]
    x = learned.matrix(rows, T, learned.History().at(T), {})
    assert x[0, learned.INDEX["fresh_30"]] == pytest.approx(0.5 ** (3650 / 30))
    assert x[0, learned.INDEX["english"]] == 1.0


def test_an_empty_date_counts_as_old_not_nan():
    vids = world(n=4, plays=0)
    rows = [dict(v, published="", language=None, views=None) for v in vids]
    x = learned.matrix(rows, T, learned.History().at(T), {})
    assert not np.isnan(x).any()
    assert x[0, learned.INDEX["fresh_30"]] == pytest.approx(0.5 ** (3650 / 30))


def test_the_fit_learns_that_the_liked_franchise_predicts_a_play_and_is_adopted_when_it_beats_the_hand_rule():
    world()
    f = learned.fit(NOW, None)
    assert f is not None
    assert f.figures["events"] > 60 and f.figures["test_events"] > 0
    assert f.weights[learned.INDEX["tag1_14"]] > 0  # the liked franchise is what the fit leans on
    assert f.adopted == (f.figures["fitted"] <= f.figures["hand"])
    assert f.version == "tubes-fit-2026-02-01"
    assert len(f.weights) == len(learned.FEATURES) + 1


def test_a_fit_that_does_not_beat_the_weights_in_use_is_not_adopted():
    world()
    strong = learned.Weights("kept", np.concatenate([np.zeros(len(learned.FEATURES)), [0.0]]))
    strong.w[learned.INDEX["tag1_14"]] = 12.0  # an excellent rule for this world
    f = learned.fit(NOW, strong)
    assert f is not None and "active" in f.figures
    assert f.adopted == (f.figures["fitted"] <= min(f.figures["hand"], f.figures["active"]))


def test_too_little_to_fit_is_none():
    seed()
    assert learned.fit(NOW, None) is None  # fewer than a hundred videos shown


def test_a_stored_fit_is_read_back_only_when_adopted_and_the_latest_adopted_wins():
    world()
    f = learned.fit(NOW, None)
    assert f is not None
    assert learned.active() is None  # nothing stored: the hand rule
    learned.save(replace_fit(f, "tubes-fit-a", True), NOW - datetime.timedelta(days=2))
    learned.save(replace_fit(f, "tubes-fit-b", False), NOW - datetime.timedelta(days=1))
    learned.reset()
    got = learned.active()
    assert got is not None and got.version == "tubes-fit-a"  # the later one was not adopted
    learned.save(replace_fit(f, "tubes-fit-c", True), NOW)
    learned.reset()
    got = learned.active()
    assert got is not None and got.version == "tubes-fit-c"
    for i in range(30):  # many daily snapshots of other kinds do not push the fit out of view
        learned.save(replace_fit(f, f"tubes-fit-x{i}", False), NOW + datetime.timedelta(days=i + 1))
    learned.reset()
    got = learned.active()
    assert got is not None and got.version == "tubes-fit-c"
    assert got.w == pytest.approx(f.weights)
    learned.save(replace_fit(f, "tubes-fit-c", True), NOW)  # a version is stored once: a second is quietly ignored


def replace_fit(f: learned.Fit, version: str, adopted: bool) -> learned.Fit:
    return learned.Fit(version, f.weights, adopted, f.figures)


def test_run_fits_stores_and_never_raises(monkeypatch):
    world()
    f = learned.run(NOW)
    assert f is not None
    assert upnext.DecisionLog(db.engine(), upnext.RECOMMEND).latest_snapshot() is not None

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(learned, "fit", broken)
    assert learned.run(NOW) is None


def test_the_day_is_fitted_once_whether_or_not_it_works(monkeypatch):
    started = []
    monkeypatch.setattr(learned, "SPAWN", lambda work: started.append(work))
    learned.ensure(NOW)
    learned.ensure(NOW + datetime.timedelta(hours=3))
    assert len(started) == 1
    learned.ensure(NOW + datetime.timedelta(days=1))
    assert len(started) == 2


def test_lists_are_ordered_by_the_fitted_weights_when_there_are_any(monkeypatch):
    world()
    w = np.zeros(len(learned.FEATURES) + 1)
    w[learned.INDEX["tag1_14"]] = 8.0
    w[-1] = -2.0
    monkeypatch.setattr(learned, "active", lambda: learned.Weights("t", w))
    from tubes import library

    got = library.videos(limit=10, now=NOW.isoformat(), sort=library.RECOMMENDED, draw=False)["videos"]
    assert len(got) == 10
    taste = recommended.Taste(NOW)
    taste.load([v["id"] for v in got])
    assert taste.fitted is not None
    scores = [taste.desirability(v) for v in got]
    assert (
        scores == sorted(scores, reverse=True) or len({v["channel_id"] for v in got}) > 1
    )  # spread may reorder, never invert the lead
    assert taste.parts(got[0])["affinity"] > 0  # the logged features see the tags too
    assert {v["channel_id"] for v in got[:5]} == {CHANNELS[0]["id"]}  # the liked franchise's channel leads


def test_an_empty_list_has_no_rows_and_a_date_with_no_zone_is_utc():
    assert learned.matrix([], T, learned.History().at(T), {}).shape == (0, len(learned.FEATURES))
    assert learned.age_days("2026-01-31T12:00:00", T) == pytest.approx(1.0)


def test_a_library_with_few_plays_is_not_fitted_and_a_gone_video_still_shapes_the_history():
    vids = world(n=150, plays=10)
    assert learned.fit(NOW, None) is None  # fewer than sixty events
    assert learned.run(NOW) is None  # and nothing is stored
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = '2026-01-01T00:00:00Z' WHERE id = ?", (vids[0]["id"],))
        con.execute(
            "INSERT INTO plays (video_id, at, outcome, watched, length) VALUES ('nosuchvideo', '2026-01-20T00:00:00+00:00', 'full', 5, 5)"
        )
    a = learned.history_now(NOW)  # a play of a video that is not in the library is passed over
    assert a.chan[1]


def test_a_gone_played_video_is_kept_for_the_history(monkeypatch):
    vids = world()
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = '2026-01-01T00:00:00Z' WHERE id = ?", (vids[0]["id"],))
    f = learned.fit(NOW, None)
    assert f is not None  # its play still shapes the history, though it cannot be a negative


def test_damaged_stored_weights_leave_the_hand_rule(caplog):
    world()
    log = upnext.DecisionLog(db.engine(), upnext.RECOMMEND)
    log.save_snapshot("tubes-fit-bad", {"kind": "tubes-fit", "adopted": True, "weights": {"chan_4": 1.0}}, at=T)
    learned.reset()
    assert learned.active() is None
    assert "could not be read" in caplog.text


def test_a_database_that_fails_does_not_stop_a_list_or_the_day_starting(monkeypatch, caplog):
    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(learned.db, "connect", broken)
    learned.ensure(NOW)
    assert "could not be started" in caplog.text


def test_a_fitted_list_with_no_ids_reads_no_tags_and_asking_without_weights_is_an_error(monkeypatch):
    world()
    taste = recommended.Taste(NOW)
    with pytest.raises(RuntimeError):
        taste.desirabilities([])
    monkeypatch.setattr(learned, "active", lambda: learned.Weights("t", np.zeros(len(learned.FEATURES) + 1)))
    taste = recommended.Taste(NOW)
    taste.load([])
    assert taste.all_tags == {}
    taste.load(None)
    assert taste.all_tags
