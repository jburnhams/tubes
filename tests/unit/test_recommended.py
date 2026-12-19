"""Recommended: what makes a video appeal, the order that makes of a list (a search counting how close each title is), and the lists reading it."""

import datetime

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
    # the watched channel's unseen first, its seen one still above an unwatched channel's unseen
    assert got == ["bbbbbbbbbbb", "aaaaaaaaaaa", "ccccccccccc", "ddddddddddd"]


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
    assert recommended.match(["shelf", "building"], "Shelf building") == 1.0
    assert recommended.match(["shelf", "building"], "Building a wooden shelf") < recommended.match(
        ["shelf", "building"], "Shelf building tips"
    )
    assert recommended.match([], "x") == 0.0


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


def test_blend_scales_similarity_over_the_list():
    seed(videos=vids(("aaaaaaaaaaa", 0, "2026-01-02T00:00:00Z", "A"), ("bbbbbbbbbbb", 0, "2026-01-02T00:00:00Z", "B")))
    taste = recommended.Taste(recommended.now_of(NOW))
    rows = [dict(id="aaaaaaaaaaa", channel_id=CHANNELS[0]["id"], published="2026-01-02T00:00:00Z")]
    rows.append(dict(rows[0], id="bbbbbbbbbbb"))
    got = recommended.blend({"aaaaaaaaaaa": 0.9, "bbbbbbbbbbb": 0.5}, taste, rows, 0.6)
    assert got["aaaaaaaaaaa"] - got["bbbbbbbbbbb"] == pytest.approx(
        0.6
    )  # the nearest is worth all the share, the farthest none
    assert recommended.blend({}, taste, rows, 0.6)["aaaaaaaaaaa"] == pytest.approx(
        0.6 + 0.4 * taste.desirability(rows[0])
    )
    assert datetime.datetime.fromisoformat(NOW).year == 2026
