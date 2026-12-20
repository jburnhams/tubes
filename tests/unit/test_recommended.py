"""Recommended: what makes a video appeal, the order that makes of a list (a search counting how close each title is), and the lists reading it."""

import pytest
from library import CHANNELS, seed, video

from tubes import db, library, recommended

NOW = "2026-02-01T12:00:00+00:00"


def play(video_id: str, outcome: str, at: str = "2026-01-30T12:00:00+00:00") -> None:
    with db.connect() as con:
        con.execute("INSERT INTO plays (video_id, at, outcome) VALUES (?, ?, ?)", (video_id, at, outcome))


def vids(*specs: tuple[str, int, str, str]):
    """`(id, channel, published, title)` of each video."""
    return [video(i, c, p, t) for i, c, p, t in specs]


def ids(page: dict) -> list[str]:
    return [v["id"] for v in page["videos"]]


def test_a_missing_or_unreadable_date_counts_as_old():
    now = recommended.now_of(NOW)
    assert recommended.age_days(None, now) == recommended.age_days("not a date", now) == recommended.FRESH_DAYS * 4
    assert recommended.age_days("2026-01-31T12:00:00Z", now) == pytest.approx(1.0)
    assert recommended.age_days("2027-01-01T00:00:00Z", now) == 0.0  # not yet: as new as can be
    assert recommended.age_days("2026-01-31", now) == pytest.approx(1.5)  # no zone: UTC, not an error


def test_unseen_new_videos_of_a_watched_channel_come_first_and_watched_ones_last():
    seed(
        videos=vids(
            ("aaaaaaaaaaa", 0, "2026-01-01T00:00:00Z", "Old unseen"),
            ("bbbbbbbbbbb", 0, "2026-01-20T00:00:00Z", "New unseen"),
            ("ccccccccccc", 0, "2026-01-25T00:00:00Z", "Newest but seen"),
            ("ddddddddddd", 1, "2026-01-30T00:00:00Z", "Other channel"),
        )
    )
    play("ccccccccccc", "full")
    got = recommended.order(library._candidates("", ["(1 = 1)"], []), now=NOW)
    # the watched channel's new unseen video first; a new video of another channel comes before its old unseen one (freshness counts for as much
    # as liking, and a channel's second video pays SPREAD); the seen one is last
    assert got == ["bbbbbbbbbbb", "ddddddddddd", "aaaaaaaaaaa", "ccccccccccc"]


def test_one_channel_does_not_fill_the_top_but_keeps_its_own_order():
    big = [(f"big{i:08d}", 0, f"2026-01-{i + 1:02d}T00:00:00Z", f"Big {i}") for i in range(10)]
    small = [(f"sml{i:08d}", 1, "2025-12-01T00:00:00Z", f"Small {i}") for i in range(3)]
    seed(videos=vids(*big, *small))
    for i in range(10):
        play(f"big{i:08d}", "partial")  # the big channel is the favourite
    got = recommended.order(library._candidates("", ["(1 = 1)"], []), now=NOW)
    firsts = got[:12]
    assert any(v.startswith("sml") for v in firsts)  # the others come in between
    own = [v for v in got if v.startswith("big")]
    assert own == sorted(own, reverse=True)  # the big channel's own order is its newest first


def test_a_search_puts_the_closest_title_first_unless_the_other_appeals_much_more():
    seed(
        videos=vids(
            ("aaaaaaaaaaa", 0, "2026-01-30T00:00:00Z", "Shelf building tips and tricks for beginners and experts"),
            ("bbbbbbbbbbb", 0, "2026-01-29T00:00:00Z", "Shelf building"),
            ("ccccccccccc", 1, "2026-01-28T00:00:00Z", "Building a wooden shelf"),
        )
    )
    page = library.videos(search="shelf building", sort="recommended", now=NOW)
    assert ids(page)[0] == "bbbbbbbbbbb"  # the same words, nothing else: the closest


def test_pages_read_on_after_the_cursor_and_agree_whatever_is_played_meanwhile():
    seed(videos=vids(*[(f"vid{i:08d}", i % 2, f"2026-01-{i + 1:02d}T00:00:00Z", f"Video {i}") for i in range(9)]))
    first = library.videos(limit=4, sort="recommended", now=NOW)
    assert len(first["videos"]) == 4 and first["has_more"] is True
    for v in first["videos"]:
        play(v["id"], "full")  # watching them changes the scores, not the ranking the scroll holds
    second = library.videos(limit=4, sort="recommended", now=NOW, after=library.cursor(first["videos"][-1]))
    third = library.videos(limit=4, sort="recommended", now=NOW, after=library.cursor(second["videos"][-1]))
    every = ids(first) + ids(second) + ids(third)
    assert len(every) == len(set(every)) == 9 and third["has_more"] is False
    recommended.reset()
    assert (
        ids(library.videos(limit=9, sort="recommended", now=NOW)) != every
    )  # asked afresh, what was watched goes last


def test_a_video_that_went_is_passed_over_within_the_kept_ranking():
    seed(videos=vids(*[(f"vid{i:08d}", 0, f"2026-01-{i + 1:02d}T00:00:00Z", f"Video {i}") for i in range(5)]))
    every = ids(library.videos(limit=5, sort="recommended", now=NOW))
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = '2026-01-31T00:00:00+00:00' WHERE id = ?", (every[1],))
    page = library.videos(limit=3, sort="recommended", now=NOW)
    assert ids(page) == [every[0], every[2], every[3]] and page["has_more"] is True


def test_a_channel_a_tag_and_filters_are_lists_of_their_own():
    seed(
        channels=CHANNELS,
        videos=vids(("aaaaaaaaaaa", 0, "2026-01-02T00:00:00Z", "A"), ("ccccccccccc", 1, "2026-01-01T00:00:00Z", "C")),
    )
    assert ids(library.videos(channel_id=CHANNELS[1]["id"], sort="recommended", now=NOW)) == ["ccccccccccc"]
    assert ids(library.videos(sort="recommended", now=NOW)) == ["aaaaaaaaaaa", "ccccccccccc"]
    assert ids(library.videos(sort="new", now=NOW)) == ["aaaaaaaaaaa", "ccccccccccc"]
    assert ids(library.videos(sort="old", now=NOW)) == [
        "ccccccccccc",
        "aaaaaaaaaaa",
    ]  # the strict orders are still there


def test_a_ranking_is_kept_for_its_time_only():
    t = [0.0]
    calls: list[int] = []

    def build():
        calls.append(1)
        return ["x"]

    assert recommended.kept("k", build, lambda: t[0]) == ["x"] and recommended.kept("k", build, lambda: t[0]) == ["x"]
    assert len(calls) == 1
    t[0] += recommended.TTL + 1
    recommended.kept("k", build, lambda: t[0])
    assert len(calls) == 2


def test_a_play_counts_the_time_given_and_the_proportion_seen():
    cap = recommended.PLAY_CAP
    w = recommended.play_weight
    assert w("full", 120.0, 120.0) == pytest.approx((120.0 / cap + 1) / 2)
    assert w("full", 7200.0, 7200.0) == pytest.approx(
        1.0
    )  # a film played through: all the time that counts and all of it
    assert w("full", 7000.0, 7800.0) > w("partial", 1800.0, 7800.0)  # stopped at the credits is a full play
    assert w("partial", 300.0, 600.0) == pytest.approx((300.0 / cap + 0.5) / 2)  # half of a short video
    assert w("partial", 300.0, None) == pytest.approx(300.0 / cap)  # no length: time alone
    assert w("partial", None, 600.0) == 0.5 and w("short", None, None) == 0.1  # no seconds kept: the outcome's weight
    assert w("none", 0.0, 600.0) == 0.0


def test_a_channel_is_liked_by_the_time_and_proportion_watched_not_the_number_of_plays():
    seed(
        videos=vids(
            ("aaaaaaaaaaa", 0, "2026-01-01T00:00:00Z", "Short one"),
            ("bbbbbbbbbbb", 1, "2026-01-02T00:00:00Z", "A long film"),
        )
    )
    at = "2026-01-30T12:00:00+00:00"
    with db.connect() as con:
        con.execute(
            "INSERT INTO plays (video_id, at, outcome, watched, length) VALUES (?, ?, ?, ?, ?)",
            ("aaaaaaaaaaa", at, "short", 20.0, 600.0),
        )
        con.execute(
            "INSERT INTO plays (video_id, at, outcome, watched, length) VALUES (?, ?, ?, ?, ?)",
            ("bbbbbbbbbbb", at, "full", 7000.0, 7200.0),
        )
    liked = recommended.affinity(recommended.now_of(NOW))
    assert liked[CHANNELS[1]["id"]] == pytest.approx(1.0)
    assert liked[CHANNELS[0]["id"]] < 0.1


def test_a_video_of_a_liked_franchise_is_liked_in_another_channel_too():
    seed(
        videos=vids(
            ("aaaaaaaaaaa", 0, "2026-01-01T00:00:00Z", "Watched"),
            ("bbbbbbbbbbb", 1, "2026-01-01T00:00:00Z", "Same franchise, other channel"),
            ("ccccccccccc", 1, "2026-01-01T00:00:00Z", "Nothing in common"),
        )
    )
    with db.connect() as con:
        for v, t, k in (
            ("aaaaaaaaaaa", "franchise", "pups"),
            ("bbbbbbbbbbb", "franchise", "pups"),
            ("ccccccccccc", "genre", "family"),  # genre counts, but for little
            ("aaaaaaaaaaa", "genre", "family"),
        ):
            con.execute(
                "INSERT INTO item_tags (owner, owner_id, type, key, source) VALUES ('video', ?, ?, ?, 'person')",
                (v, t, k),
            )
    play("aaaaaaaaaaa", "full")
    taste = recommended.Taste(recommended.now_of(NOW))
    assert taste.tags == {("franchise", "pups"): 1.0, ("genre", "family"): 1.0}
    taste.load(["bbbbbbbbbbb", "ccccccccccc"])
    rows = {r["id"]: r for r in library.videos(limit=10, now=NOW)["videos"]}
    b, c = taste.parts(rows["bbbbbbbbbbb"])["affinity"], taste.parts(rows["ccccccccccc"])["affinity"]
    assert b == pytest.approx(
        0.5
    )  # one liked tag: the mean of its share and nothing; its channel is not watched and does not matter
    assert c == pytest.approx(recommended.TAG_TYPES["genre"] / 2)  # only a broad tag in common
    assert taste.parts(dict(id="zzzzzzzzzzz", channel_id=CHANNELS[0]["id"], published=None))[
        "affinity"
    ] == pytest.approx(recommended.CHANNEL_SHARE)


def test_tags_are_read_for_every_video_when_no_ids_are_given_and_not_at_all_when_none_is_liked():
    seed(
        videos=vids(
            ("aaaaaaaaaaa", 0, "2026-01-01T00:00:00Z", "One"), ("bbbbbbbbbbb", 1, "2026-01-01T00:00:00Z", "Two")
        )
    )
    taste = recommended.Taste(recommended.now_of(NOW))
    taste.load()  # nothing watched: nothing to look for
    assert taste.tagged == {}
    with db.connect() as con:
        for v in ("aaaaaaaaaaa", "bbbbbbbbbbb"):
            con.execute(
                "INSERT INTO item_tags (owner, owner_id, type, key, source) VALUES ('video', ?, 'topic', 'trains', 'person')",
                (v,),
            )
    with db.connect() as con:  # the same key under a type that is not counted, and a play that said nothing
        con.execute(
            "INSERT INTO item_tags (owner, owner_id, type, key, source) VALUES ('video', 'bbbbbbbbbbb', 'genre', 'trains', 'person')"
        )
    play("bbbbbbbbbbb", "none")
    play("aaaaaaaaaaa", "full")
    taste = recommended.Taste(recommended.now_of(NOW))
    taste.load()
    assert taste.tagged == {"aaaaaaaaaaa": [1.0], "bbbbbbbbbbb": [1.0]}
    assert set(taste.tagged) == {"aaaaaaaaaaa", "bbbbbbbbbbb"}
    big = recommended.Taste(recommended.now_of(NOW))
    big.load([f"{i:011d}" for i in range(501)])  # too many to name: read them all
    assert set(big.tagged) == {"aaaaaaaaaaa", "bbbbbbbbbbb"}


def test_no_videos_is_no_tag_query():
    play_tag = db.connect  # a liked tag exists, so a query would be made for any ids given
    seed(videos=vids(("aaaaaaaaaaa", 0, "2026-01-01T00:00:00Z", "One")))
    with play_tag() as con:
        con.execute(
            "INSERT INTO item_tags (owner, owner_id, type, key, source) VALUES ('video', 'aaaaaaaaaaa', 'topic', 'trains', 'person')"
        )
    play("aaaaaaaaaaa", "full")
    taste = recommended.Taste(recommended.now_of(NOW))
    taste.load([])
    assert taste.tagged == {}


def test_a_ranking_past_its_ttl_is_shown_while_one_fresh_one_is_built_behind_it(monkeypatch):
    monkeypatch.setattr(recommended, "STALE", recommended.TTL * 4)
    queued = []
    monkeypatch.setattr(recommended, "REFRESH", queued.append)
    t = [0.0]
    built = iter([["a"], ["b"], ["c"]])
    key = "stale-list"
    assert recommended.kept(key, lambda: next(built), lambda: t[0]) == ["a"]
    t[0] += recommended.TTL + 1
    assert recommended.kept(key, lambda: next(built), lambda: t[0]) == ["a"]  # still the old one, a build queued
    assert recommended.kept(key, lambda: next(built), lambda: t[0]) == ["a"]  # and only one
    assert len(queued) == 1
    queued[0]()
    assert recommended.kept(key, lambda: next(built), lambda: t[0]) == ["b"]
    t[0] += recommended.STALE + 1  # too old to show: built in line
    assert recommended.kept(key, lambda: next(built), lambda: t[0]) == ["c"]


def test_a_refresh_that_fails_lets_the_next_visit_try_again(monkeypatch):
    monkeypatch.setattr(recommended, "STALE", recommended.TTL * 4)
    queued = []
    monkeypatch.setattr(recommended, "REFRESH", queued.append)
    t = [0.0]
    recommended.kept("k2", lambda: ["a"], lambda: t[0])
    t[0] += recommended.TTL + 1

    def boom() -> list[str]:
        raise RuntimeError("down")

    recommended.kept("k2", boom, lambda: t[0])
    with pytest.raises(RuntimeError):
        queued[0]()
    recommended.kept("k2", lambda: ["z"], lambda: t[0])
    assert len(queued) == 2


def test_an_inline_refresh_runner_and_a_busy_background_build_do_not_deadlock_or_clear_each_others_marker(monkeypatch):
    monkeypatch.setattr(recommended, "STALE", recommended.TTL * 4)
    monkeypatch.setattr(recommended, "REFRESH", lambda work: work())  # in line: must not hold the lock
    t = [0.0]
    recommended.kept("k3", lambda: ["a"], lambda: t[0])
    t[0] += recommended.TTL + 1
    assert recommended.kept("k3", lambda: ["b"], lambda: t[0]) == ["a"]
    assert recommended.kept("k3", lambda: ["c"], lambda: t[0]) == ["b"]
    monkeypatch.setattr(recommended, "REFRESH", lambda work: None)  # a background build that is still running
    t[0] += recommended.TTL + 1
    recommended.kept("k3", lambda: ["d"], lambda: t[0])
    t[0] += recommended.STALE + 1
    assert recommended.kept("k3", lambda: ["e"], lambda: t[0]) == ["e"]  # too old: built in line
    assert any(k[1] == "k3" for k in recommended._BUILDING)  # the running build's marker is still there


def test_only_so_many_lists_are_kept(monkeypatch):
    monkeypatch.setattr(recommended, "MAX_KEPT", 3)
    t = [0.0]
    for i in range(6):
        t[0] += 1
        recommended.kept(f"list{i}", lambda i=i: [str(i)], lambda: t[0])
    assert len(recommended._KEPT) <= 3
    assert recommended.kept("list5", lambda: ["new"], lambda: t[0]) == ["5"]  # the newest survived


def test_a_watched_video_makes_every_ranking_in_use_out_of_date_and_made_again_in_a_thread(monkeypatch):
    queued = []
    monkeypatch.setattr(recommended, "REFRESH", queued.append)
    monkeypatch.setattr(recommended, "STALE", 3600.0)
    t = [0.0]
    made = iter([["a"], ["b"], ["c"], ["d"]])
    recommended.kept("home", lambda: next(made), lambda: t[0])
    assert recommended.kept("home", lambda: next(made), lambda: t[0]) == [
        "a"
    ]  # nothing watched: kept, whatever its age under TTL
    t[0] += 3600
    assert recommended.kept("home", lambda: next(made), lambda: t[0]) == ["a"]
    recommended.changed(lambda: t[0])
    assert len(queued) == 1
    queued[0]()  # the thread makes it again
    assert recommended.kept("home", lambda: next(made), lambda: t[0]) == ["b"]  # fresh, no wait


def test_a_ranking_out_of_date_is_shown_while_the_next_visit_makes_it_again(monkeypatch):
    queued = []
    monkeypatch.setattr(recommended, "REFRESH", queued.append)
    monkeypatch.setattr(recommended, "STALE", 3600.0)
    t = [0.0]
    recommended.kept("h2", lambda: ["a"], lambda: t[0])
    recommended.changed(lambda: t[0])  # the thread has not run yet
    assert recommended.kept("h2", lambda: ["b"], lambda: t[0]) == ["a"]


def test_one_list_failing_does_not_stop_the_others_from_being_made_again(monkeypatch, caplog):
    queued = []
    monkeypatch.setattr(recommended, "REFRESH", queued.append)
    t = [0.0]

    def boom() -> list[str]:
        raise RuntimeError("down")

    recommended.kept("x1", lambda: ["a"], lambda: t[0])
    recommended.kept("x2", lambda: ["b"], lambda: t[0])
    for k in list(recommended._KEPT):
        at, ids, gen, _ = recommended._KEPT[k]
        recommended._KEPT[k] = (at, ids, gen, boom if k[1] == "x1" else (lambda: ["fresh"]))
    recommended.changed(lambda: t[0])
    queued[0]()
    assert recommended.kept("x2", lambda: ["no"], lambda: t[0]) == ["fresh"]
    assert not recommended._BUILDING
