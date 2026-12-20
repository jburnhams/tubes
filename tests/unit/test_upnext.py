"""Up next picked by the shared recommender: what the score is made of, that the same videos do not come round, what is logged, and the way back to a random pick."""

import datetime

import numpy as np
import pytest
from library import CHANNELS, seed, video

from tubes import db, recommended, settings, similar, upnext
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
    assert (d.surface, d.mode, d.size, d.preset.version) == ("up_next", "sample", 8, "upnext@2")
    assert [o.activity for o in d.offered] == ids
    assert len(d.candidates) == 15
    assert [e.activity for e in log.events(d.id)] == ids
    assert {e.name for e in log.events(d.id)} == {"offered"}


def test_a_channel_that_has_been_watched_and_what_is_new_score_higher() -> None:
    chans, vids = library()
    now = upnext._time(NOW)
    play("big00000000", "full")
    play("big00000001", "partial")
    liked = recommended.affinity(now)
    assert liked == {chans[0]["id"]: 1.0}
    assert recommended.finished() == {"big00000000"}
    acts = {a.id: a for a in upnext.activities(vids, now, upnext.DecisionLog(db.engine(), RECOMMEND))}
    assert acts["big00000000"].desirability < acts["big00000002"].desirability  # seen vs unseen, same channel
    assert acts["sml00000000"].features["fresh"] > acts["big00000002"].features["fresh"]
    assert (
        acts["big00000002"].features["affinity"] == recommended.CHANNEL_SHARE
        and acts["sml00000000"].features["affinity"] == 0.0
    )


def test_what_was_offered_lately_gives_way_and_one_channel_does_not_fill_the_list() -> None:
    library(big=40, small=6)
    firsts: set[str] = set()
    with_small = 0
    for i in range(25):
        got = upnext.pick(6, now=f"2026-02-01T12:{i:02d}:00+00:00")
        firsts.add(got[0]["id"])
        with_small += any(v["channel_id"] == "UC" + "s" * 22 for v in got)
    # Over 10 runs of this (2026-12-14) the first video took 19 to 22 different values and the small channel (a seventh of the
    # library) was in 12 to 21 of the 25 lists: the bounds leave room for the draw's own spread.
    assert len(firsts) > 8  # not the same first video each time
    assert with_small >= 6  # the small channel is in lists though the big one has most of the videos
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    seen = upnext.shown_lately(log, upnext._time("2026-02-01T13:00:00+00:00"))
    assert max(seen.values()) > 0.0
    assert len(seen) > 30


def test_a_video_offered_just_now_scores_lower_than_the_same_one_not_offered() -> None:
    library(big=1, small=1)
    for v in ("big00000000", "sml00000000"):
        with db.connect() as con:  # alike in every way: no plays, the same age
            con.execute("UPDATE videos SET published = ? WHERE id = ?", ("2026-01-01T00:00:00Z", v))
    now = upnext._time(NOW)
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    d = upnext.pick(2, now=NOW)  # an offer of both, to hang events on, then only the first one again
    (decision,) = log.decisions()
    log.observe(decision.id, "offered", at=now.timestamp() - 3600, activity="big00000000")
    acts = {a.id: a for a in upnext.activities(d, now, log)}
    assert acts["big00000000"].exposure > acts["sml00000000"].exposure > 0
    assert upnext.recommend.utility(acts["big00000000"], upnext.PRESET) < upnext.recommend.utility(
        acts["sml00000000"], upnext.PRESET
    )


def test_old_decisions_are_pruned() -> None:
    library()
    upnext.pick(3, now="2026-01-01T00:00:00+00:00")
    upnext.pick(3, now="2026-03-01T00:00:00+00:00")
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    got = log.decisions()
    assert len(got) == 1 and datetime.datetime.fromtimestamp(got[0].at, datetime.UTC).month == 3
    assert {e.decision for e in log.events()} == {got[0].id}


def test_an_empty_library_offers_nothing_and_logs_nothing() -> None:
    assert upnext.pick(5, now=NOW) == []
    assert upnext.DecisionLog(db.engine(), RECOMMEND).decisions() == []


def test_with_the_setting_off_or_on_a_failure_it_is_the_best_of_the_blend_first(monkeypatch, caplog) -> None:
    library()
    monkeypatch.setenv("TUBES_UP_NEXT_ENGINE", "false")
    first = upnext.suggested(4, now=NOW)
    assert len(first) == 4 and upnext.suggested(4, now=NOW) == first  # no draw: the same list again
    assert upnext.DecisionLog(db.engine(), RECOMMEND).decisions() == []
    monkeypatch.setenv("TUBES_UP_NEXT_ENGINE", "true")

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(upnext, "pick", broken)
    assert upnext.suggested(4, now=NOW) == first
    assert "picking failed" in caplog.text
    assert settings.get("up_next_engine") == "true"


def embed(vectors: dict[str, tuple[float, ...]]) -> None:
    def vec(*xs: float) -> np.ndarray:
        v = np.zeros(similar.DIMENSIONS, dtype=np.float32)
        v[: len(xs)] = xs
        return v

    similar.save({k: vec(*x) for k, x in vectors.items()})


def test_up_next_beside_a_video_is_near_it_mixed_with_what_is_recommended() -> None:
    library(big=4, small=3)
    embed(  # the video playing, then near and far ones; the far ones are the newer, small channel's
        {
            "big00000000": (1, 0),
            "big00000001": (1, 0.4),
            "big00000002": (1, 1.5),
            "big00000003": (0, 1),
            "sml00000000": (1, 0.8),
            "sml00000001": (0.2, 1),
            "sml00000002": (0, -1),
        }
    )
    got = upnext.best(10, now=NOW, current="big00000000")
    ids = [v["id"] for v in got]
    assert "big00000000" not in ids and len(ids) == 6  # not itself
    assert ids[0] == "big00000001"  # the nearest first, when what is recommended is much the same
    # watching the small channel's videos makes them worth more, enough to come before a nearer one of the big channel
    for _ in range(3):  # watched repeatedly: its videos count more than the big channel's two plays
        for i in range(3):
            play(f"sml0000000{i}", "partial")
    assert upnext.best(10, now=NOW, current="big00000000")[0]["id"] == "sml00000000"
    d = upnext.pick(5, now=NOW, current="big00000000")
    assert "big00000000" not in [v["id"] for v in d] and len(d) == 5
    (decision,) = upnext.DecisionLog(db.engine(), RECOMMEND).decisions()
    assert decision.surface == "up_next" and {"similarity", "unseen"} <= set(decision.candidates[0].features)


def test_a_video_with_no_vector_falls_back_to_the_top_of_the_recommended_order() -> None:
    library()
    got = upnext.best(5, now=NOW, current="big00000000")
    assert len(got) == 5 and "big00000000" not in [v["id"] for v in got]


def test_home_row_is_near_the_last_watched_and_is_empty_without_embeddings() -> None:
    library(big=3, small=3)
    assert upnext.suggested(5, now=NOW, seeds=["big00000000"], home=True) == []  # nothing embedded
    embed(
        {
            "big00000000": (1, 0),
            "big00000001": (0, 1),
            "big00000002": (1, 1),
            "sml00000000": (1, 0.5),
            "sml00000001": (0.5, 1),
            "sml00000002": (-1, 0),
        }
    )
    got = upnext.pick(5, now=NOW, seeds=["big00000000", "big00000001"], home=True)
    assert {"big00000000", "big00000001"}.isdisjoint(v["id"] for v in got) and len(got) == 4  # not the ones watched
    (decision,) = upnext.DecisionLog(db.engine(), RECOMMEND).decisions()
    assert decision.surface == "home_similar"


def test_a_play_soon_after_an_offer_is_noted_on_the_decision_that_offered_it() -> None:
    from tubes import viewing

    library()
    got = upnext.pick(3, now=NOW)
    viewing.start(got[0]["id"], now="2026-02-01T12:05:00+00:00", source="up_next")
    other = next(v for v in ("big00000009", "big00000010", "big00000011") if v not in {g["id"] for g in got})
    viewing.start(other, now="2026-02-01T12:06:00+00:00")  # not offered: nothing to note
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    (d,) = log.decisions()
    assert [(e.name, e.activity) for e in log.events(d.id) if e.name == "played"] == [("played", got[0]["id"])]


def test_no_videos_by_id_is_no_query() -> None:
    from tubes import library as lib

    assert lib.by_ids([]) == []


def test_the_kept_list_is_made_when_a_video_newly_counts_as_watched_and_is_read_as_it_is(monkeypatch) -> None:
    from tubes import viewing

    library(big=3, small=3)
    embed({"big00000000": (1, 0), "big00000001": (0, 1), "big00000002": (1, 1), "sml00000000": (1, 0.5)})
    assert upnext.stored_ids() == []  # nothing watched
    first = viewing.start("big00000000")
    viewing.report(first["play_id"], position=5, watched=5, length=600)  # a look: not watched
    assert upnext.stored_ids() == []
    viewing.report(first["play_id"], position=300, watched=300, length=600)
    ids = upnext.stored_ids()
    assert ids and "big00000000" not in ids
    monkeypatch.setattr(
        upnext, "refresh", lambda *a, **k: pytest.fail("a second report of the same play does not make it again")
    )
    viewing.report(first["play_id"], position=310, watched=310, length=600)
    assert upnext.stored_ids() == ids and [v["id"] for v in upnext.stored(2)] == ids[:2]


def test_a_damaged_kept_list_is_made_again(monkeypatch) -> None:
    library()
    with db.connect() as con:
        con.execute("INSERT INTO meta (key, value) VALUES (?, 'not json')", (upnext.STORED_KEY,))
    assert upnext.stored_ids() == []
    monkeypatch.setattr(upnext, "suggested", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    with db.connect() as con:
        con.execute("INSERT INTO plays (video_id, at, outcome) VALUES ('big00000000', ?, 'full')", (NOW,))
    assert upnext.refresh() == []  # a failure is logged, never raised


def test_a_list_page_is_drawn_through_the_engine_logged_and_counted_as_shown(monkeypatch) -> None:
    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    library(big=20, small=10)
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    first = library_videos(12)
    (d,) = log.decisions()
    assert (d.surface, d.mode, d.method, d.snapshot) == (
        "list:home",
        "sample",
        "rule",
        "upnext-" + upnext._time(None).date().isoformat(),
    )
    assert len(d.candidates) == 30 and len(d.offered) == 30
    listed = [e for e in log.events() if e.name == "listed"]
    assert [e.activity for e in listed] == [o.activity for o in d.offered][:12]  # what the page shows
    assert [v["id"] for v in first] == [e.activity for e in listed]
    shown = upnext.shown_lately(log, upnext._time(None))
    assert set(shown) == {e.activity for e in listed}  # a listing counts as shown for Up next too
    upnext.played(7, listed[3].activity, None)
    assert [e.activity for e in log.events() if e.name == "played"] == [listed[3].activity]


def test_home_leaves_out_what_was_played_and_the_pages_after_the_first_read_on_where_it_stopped(monkeypatch) -> None:
    from tubes import library as lib

    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    library(big=20, small=10)
    play("big00000001", "full")
    play("big00000002", "partial")
    first = lib.videos(limit=10, sort=lib.RECOMMENDED)
    ids = [v["id"] for v in first["videos"]]
    assert "big00000001" not in ids and "big00000002" not in ids  # played: after the rest
    last = first["videos"][-1]
    second = lib.videos(limit=10, sort=lib.RECOMMENDED, after=f"{last['published']}|{last['id']}")
    more = [v["id"] for v in second["videos"]]
    assert not set(ids) & set(more) and len(more) == 10  # no repeats down the pages
    searched = lib.videos(limit=10, sort=lib.RECOMMENDED, search="big")
    assert {"big00000001", "big00000002"} <= {
        v["id"] for v in lib.videos(limit=30, sort=lib.RECOMMENDED, search="big")["videos"]
    }  # a search keeps them
    assert searched["videos"]


def test_a_video_newer_than_the_table_counts_by_its_freshness_and_a_search_reads_the_table_only(monkeypatch) -> None:
    from tubes import library as lib

    library(big=5, small=2)
    table = recommended.scores_of(lib._candidates("", ["(1 = 1)"], []))
    assert set(table) >= {"big00000001"} and all(0 <= s <= 1.5 for s, _ in table.values())
    rows = lib._candidates("", ["(1 = 1)"], [])
    gone = {k: v for k, v in table.items() if k != rows[0]["id"]}
    ordered = recommended.order(rows, None, None, table=gone)
    assert set(ordered) == {r["id"] for r in rows}
    assert recommended.cheap(rows[0], recommended.now_of(None)) > 0
    assert recommended.started() == set()


def test_the_visit_order_is_kept_a_while_and_read_back() -> None:
    assert recommended.visit("v1") is None
    assert recommended.visit("v1", ["a", "b"]) == ["a", "b"]
    assert recommended.visit("v1") == ["a", "b"]
    t = [0.0]
    recommended.visit("v2", ["c"], lambda: t[0])
    t[0] += recommended.TTL + 1
    assert recommended.visit("v2", None, lambda: t[0]) is None


def test_only_so_many_visits_are_kept(monkeypatch) -> None:
    monkeypatch.setattr(recommended, "MAX_KEPT", 2)
    t = [0.0]
    for i in range(4):
        t[0] += 1
        recommended.visit(f"v{i}", [str(i)], lambda: t[0])
    assert recommended.visit("v0", None, lambda: t[0]) is None and recommended.visit("v3", None, lambda: t[0]) == ["3"]


def test_a_ranking_made_again_after_a_watch_uses_the_table_made_again(monkeypatch) -> None:
    from tubes import library as lib

    library(big=20, small=10)
    monkeypatch.setattr(recommended, "REFRESH", lambda work: work())
    before = [v["id"] for v in lib.videos(limit=30, sort=lib.RECOMMENDED, draw=False)["videos"]]
    for _ in range(5):
        play("sml00000003", "full")  # a channel's video watched often: its channel rises
    recommended.changed()
    after = [v["id"] for v in lib.videos(limit=30, sort=lib.RECOMMENDED, draw=False)["videos"]]
    assert before != after  # the remade ranking is not the old table's


def test_a_search_draws_with_its_title_match_counted_in_and_a_page_after_a_lost_visit_reads_the_plain_order(
    monkeypatch,
) -> None:
    from tubes import library as lib

    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    library(big=8, small=4)
    rows = lib._candidates("", ["(1 = 1)"], [])
    r = recommended.ranking(rows, "sml")
    plain = recommended.ranking(rows, None)
    assert r.scores != plain.scores and len(r.ids) == len(rows)
    first = lib.videos(limit=4, sort=lib.RECOMMENDED, search="sml")
    recommended.reset()  # the order shown was lost
    last = first["videos"][-1]
    second = lib.videos(limit=4, sort=lib.RECOMMENDED, search="sml", after=f"{last['published']}|{last['id']}")
    assert second["videos"] is not None


def test_only_a_few_tables_of_scores_are_kept(monkeypatch) -> None:
    monkeypatch.setattr(recommended, "MAX_TABLES", 2)
    t = [0.0]
    for i in range(4):
        t[0] += 1
        recommended.kept((recommended.TABLE, f"t{i}"), lambda i=i: {str(i): (1.0, None)}, lambda: t[0])
    assert len([k for k in recommended._KEPT if recommended._is_table(k)]) <= 2


def library_videos(n: int) -> list:
    from tubes import library as lib

    return lib.videos(limit=n, sort=lib.RECOMMENDED)["videos"]


def test_what_a_page_showed_gives_way_to_what_it_did_not(monkeypatch) -> None:
    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    counter = iter(range(10_000))
    monkeypatch.setattr(
        upnext.secrets, "token_hex", lambda n: f"{next(counter):08x}"
    )  # the draws are seeded by the decision's id: fixed here
    library(big=30, small=30)
    ids = lambda: [v["id"] for v in library_videos(10)]
    seen: set[str] = set()
    fresh = []
    for _ in range(6):
        from tubes import recommended

        recommended.reset()  # the kept ranking would repeat the page
        page = ids()
        fresh.append(len(set(page) - seen))
        seen |= set(page)
    assert sum(fresh[1:]) > 20  # later visits bring videos not offered before


def test_the_route_draws_the_first_page_where_it_is_shown(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from tubes.server.app import create_app

    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    chans, _ = library()
    client = TestClient(create_app())
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    assert client.get("/api/videos?limit=5").status_code == 200
    assert client.get(f"/api/videos?channel={chans[0]['id']}&limit=5").status_code == 200
    assert client.get("/api/videos?q=big&limit=5").status_code == 200
    assert [d.surface for d in log.decisions()] == ["list:home", "list:channel", "list:search"]
    n = len(log.decisions())
    client.get("/api/videos?sort=new&limit=5")  # a strict order is not drawn
    assert len(log.decisions()) == n


def test_a_failure_of_the_draw_keeps_the_order(monkeypatch, caplog) -> None:
    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    library()

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(upnext.recommend, "decide", broken)
    assert len(library_videos(5)) == 5
    assert "could not be drawn" in caplog.text


def test_a_decision_names_the_days_snapshot_written_once_a_day() -> None:
    library()
    upnext.pick(4, now=NOW)
    upnext.pick(4, now=NOW)
    log = upnext.DecisionLog(db.engine(), RECOMMEND)
    assert {d.snapshot for d in log.decisions()} == {"upnext-2026-02-01"}
    snap = log.latest_snapshot()
    assert snap is not None and snap.data["fitted"] is False
    upnext.pick(4, now="2026-02-02T09:00:00+00:00")
    latest = log.latest_snapshot()
    assert latest is not None and latest.version == "upnext-2026-02-02"


def test_a_snapshot_that_cannot_be_written_leaves_the_decision_without_a_version(monkeypatch, caplog) -> None:
    library()

    def broken(self, *a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(upnext.DecisionLog, "save_snapshot", broken)
    assert upnext.snapshot(NOW) == ""
    assert len(upnext.pick(4, now=NOW)) == 4
    assert {d.snapshot for d in upnext.DecisionLog(db.engine(), RECOMMEND).decisions()} == {None}
    assert "snapshot could not be written" in caplog.text


def test_code_that_only_needs_the_top_reads_the_plain_order_and_draws_nothing(monkeypatch) -> None:
    from tubes import library as lib

    monkeypatch.setattr(upnext, "LIST_DRAW", True)
    library()
    lib.videos(limit=5, sort=lib.RECOMMENDED, draw=False)
    assert upnext.DecisionLog(db.engine(), RECOMMEND).decisions() == []
    lib.videos(limit=5, sort=lib.RECOMMENDED)
    assert len(upnext.DecisionLog(db.engine(), RECOMMEND).decisions()) == 1
