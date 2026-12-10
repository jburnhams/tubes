import pytest
from library import CHANNELS, VIDEOS, seed

from tubes import cache, catalogue, db, library


def test_status_before_any_sync(monkeypatch):
    assert library.status() == dict(synced=None, channels=0, videos=0, hidden=0, live=0, filtered=0, configured=False)
    monkeypatch.setenv("YOUTUBE_API_KEY", "k")
    assert library.status()["configured"] is True


def test_channels_by_title_with_counts():
    seed()
    seed(channels=[dict(CHANNELS[0], id="UCempty", title="Alpha")], videos=[], synced=None)
    got = library.channels()
    assert [(c["title"], c["videos"], c["latest"]) for c in got] == [
        ("Alpha", 0, None),
        ("night sky", 2, "2026-01-02T00:00:00Z"),
        ("Workshop", 2, "2026-01-03T00:00:00Z"),
    ]
    assert library.channel("UCbbbbbbbbbbbbbbbbbbbbbb")["handle"] is None and library.channel("nope") is None
    assert {k: got[1][k] for k in ("follow", "complete", "resumable")} == dict(
        follow=True, complete=False, resumable=False
    )  # booleans on both engines


def test_videos_newest_first_in_pages_by_cursor():
    seed()
    first = library.videos(limit=2)
    assert [v["id"] for v in first["videos"]] == ["aaaaaaaaaaa", "ccccccccccc"] and first[
        "has_more"
    ] is True  # same day: the higher id first
    assert first["videos"][0]["channel"] == "Workshop" and first["videos"][0]["cache_state"] is None
    rest = library.videos(after=library.cursor(first["videos"][-1]), limit=2)
    assert [v["id"] for v in rest["videos"]] == ["bbbbbbbbbbb", "ddddddddddd"] and rest["has_more"] is False
    assert [v["id"] for v in library.videos(channel_id="UCbbbbbbbbbbbbbbbbbbbbbb")["videos"]] == [
        "ccccccccccc",
        "ddddddddddd",
    ]


def test_search_matches_words_in_any_order_and_case():
    seed()
    assert [v["id"] for v in library.videos(search="SHELF")["videos"]] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert [v["id"] for v in library.videos(search="up moon")["videos"]] == ["ddddddddddd"]
    assert library.videos(search="50%")["videos"][0]["id"] == "aaaaaaaaaaa"
    assert library.videos(search="5_%")["videos"] == []  # wildcards are literal
    assert library.videos(search="  ")["has_more"] is False and len(library.videos(search="  ")["videos"]) == 4


def test_search_narrows_by_source_length_and_upload_date():
    seed()
    with db.connect() as con:
        con.execute("UPDATE videos SET duration = 90 WHERE id = 'aaaaaaaaaaa'")
        con.execute("UPDATE videos SET duration = 3000 WHERE id = 'bbbbbbbbbbb'")
        con.execute("UPDATE videos SET duration = NULL WHERE id = 'ddddddddddd'")
        con.execute("UPDATE videos SET platform = 'iplayer' WHERE id = 'ccccccccccc'")

    def ids(**kw):
        return [v["id"] for v in library.videos(**kw)["videos"]]

    assert ids(length="short") == ["aaaaaaaaaaa"]
    assert ids(length="medium") == ["ccccccccccc"]
    assert ids(length="long") == ["bbbbbbbbbbb"]  # unknown length is in none
    assert ids(source="iplayer") == ["ccccccccccc"]
    assert ids(source="youtube") == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd"]
    assert ids(since="2026-01-02T00:00:00Z") == ["aaaaaaaaaaa", "ccccccccccc", "bbbbbbbbbbb"]
    assert ids(search="shelf", length="long") == ["bbbbbbbbbbb"]  # with words: all must hold


def test_search_sorts_by_views_and_length_and_pages_on_through_any_sort():
    seed()
    with db.connect() as con:
        for vid, views, dur in (
            ("aaaaaaaaaaa", 5, 100),
            ("bbbbbbbbbbb", 500, 900),
            ("ccccccccccc", 50, None),
            ("ddddddddddd", None, 900),
        ):
            con.execute("UPDATE videos SET views = ?, duration = ? WHERE id = ?", (views, dur, vid))

    def ids(**kw):
        return [v["id"] for v in library.videos(**kw)["videos"]]

    assert ids(sort="views") == ["bbbbbbbbbbb", "ccccccccccc", "aaaaaaaaaaa", "ddddddddddd"]  # unknown last
    assert ids(sort="longest") == ["ddddddddddd", "bbbbbbbbbbb", "aaaaaaaaaaa", "ccccccccccc"]
    assert ids(sort="shortest") == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd", "ccccccccccc"]  # unknown last
    assert ids(sort="old") == ["ddddddddddd", "bbbbbbbbbbb", "ccccccccccc", "aaaaaaaaaaa"]
    for sort in ("views", "longest", "shortest", "old", "new"):  # a page at a time reads every video once
        got: list[str] = []
        after = None
        while True:
            page = library.videos(sort=sort, limit=1, after=after)
            got += [v["id"] for v in page["videos"]]
            if not page["has_more"]:
                break
            after = library.cursor(page["videos"][-1])
        assert got == ids(sort=sort), sort
    assert ids(sort="views", channel_id=CHANNELS[1]["id"]) == ["ccccccccccc", "ddddddddddd"]


def test_search_narrows_by_kind_language_captions_quality_watching_and_saving():
    seed()
    with db.connect() as con:
        con.execute(
            "UPDATE videos SET kind = 'film', height = 1080, captions = ?, language = 'en-GB' WHERE id = 'aaaaaaaaaaa'",
            (True,),
        )
        con.execute("UPDATE videos SET language = 'fr', height = 480 WHERE id = 'bbbbbbbbbbb'")
        con.execute("INSERT INTO plays (video_id, at, outcome) VALUES ('ccccccccccc', '2026-02-01T00:00:00Z', 'full')")
        con.execute(
            "INSERT INTO plays (video_id, at, outcome) VALUES ('ddddddddddd', '2026-02-01T00:00:00Z', 'partial')"
        )
    cache.begin("ddddddddddd", cache.stamp())
    cache.finish("ddddddddddd", cache.stamp())

    def ids(**kw):
        return [v["id"] for v in library.videos(**kw)["videos"]]

    assert ids(kind="film") == ["aaaaaaaaaaa"]
    assert ids(language="en") == ["aaaaaaaaaaa"] and ids(language="fr") == ["bbbbbbbbbbb"]
    assert ids(captions=True) == ["aaaaaaaaaaa"]
    assert ids(hd=True) == ["aaaaaaaaaaa"]
    assert ids(watched="seen") == ["ccccccccccc"]
    assert ids(watched="unseen") == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd"]
    assert ids(saved=True) == ["ddddddddddd"]


def test_shuffle_and_one_video_with_its_copy():
    seed()
    assert sorted(v["id"] for v in library.shuffle()) == sorted(v["id"] for v in VIDEOS)
    assert len(library.shuffle(count=1)) == 1
    assert {v["channel_id"] for v in library.shuffle(channel_id=CHANNELS[1]["id"])} == {CHANNELS[1]["id"]}
    cache.begin("ccccccccccc", cache.stamp())
    v = library.video("ccccccccccc")
    assert (v["title"], v["channel"], v["cache_state"], v["cache_bytes"]) == (
        "Stars in winter",
        "night sky",
        "fetching",
        0,
    )


def test_videos_gone_from_youtube_are_hidden_but_still_open():
    seed()
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = 'then' WHERE id IN ('aaaaaaaaaaa', 'ccccccccccc')")
    assert [v["id"] for v in library.videos()["videos"]] == ["bbbbbbbbbbb", "ddddddddddd"]
    assert [v["id"] for v in library.videos(search="shelf")["videos"]] == ["bbbbbbbbbbb"] and len(
        library.shuffle(10)
    ) == 2
    assert [(c["videos"], c["hidden"], c["latest"]) for c in library.channels()] == [
        (1, 1, "2026-01-01T00:00:00Z"),
        (1, 1, "2026-01-02T00:00:00Z"),
    ]
    assert (library.status()["videos"], library.status()["hidden"]) == (2, 2) and library.video("aaaaaaaaaaa")[
        "gone"
    ] == "then"


def test_streams_not_over_are_hidden_but_still_open():
    seed()
    with db.connect() as con:
        con.execute("UPDATE videos SET live = 'live' WHERE id = 'aaaaaaaaaaa'")
        con.execute("UPDATE videos SET live = 'upcoming', gone = 'then' WHERE id = 'ccccccccccc'")
        con.execute("UPDATE videos SET live = 'was' WHERE id = 'bbbbbbbbbbb'")  # over: shown
    assert [v["id"] for v in library.videos()["videos"]] == ["bbbbbbbbbbb", "ddddddddddd"] and len(
        library.shuffle(10)
    ) == 2
    assert [(c["videos"], c["hidden"]) for c in library.channels()] == [(1, 1), (1, 1)]
    assert {k: library.status()[k] for k in ("videos", "hidden", "live")} == dict(
        videos=2, hidden=1, live=1
    )  # a gone stream counts once, as gone
    assert library.video("aaaaaaaaaaa")["live"] == "live"


def test_filters_hide_by_length_and_streams_and_come_back():
    seed()
    with db.connect() as con:
        con.execute("UPDATE videos SET duration = 45 WHERE id = 'aaaaaaaaaaa'")
        con.execute("UPDATE videos SET duration = 7200 WHERE id = 'bbbbbbbbbbb'")
        con.execute(
            "UPDATE videos SET duration = NULL, live = 'was' WHERE id = 'ccccccccccc'"
        )  # length not known: kept by the length limits
        con.execute(
            "UPDATE videos SET gone = 'then', duration = 30 WHERE id = 'ddddddddddd'"
        )  # gone: counted as gone, not filtered
    assert library.filters() == dict(
        min_seconds=None,
        max_seconds=None,
        streams="current",
        region=None,
        languages=[],
        unknown_language="show",
        captions="any",
        clips="show",
        promos="show",
    )
    assert catalogue.save_filters(dict(min_seconds=60, max_seconds=3600)) == dict(
        min_seconds=60,
        max_seconds=3600,
        streams="current",
        region=None,
        languages=[],
        unknown_language="show",
        captions="any",
        clips="show",
        promos="show",
    )
    assert [v["id"] for v in library.videos()["videos"]] == ["ccccccccccc"] and [
        v["id"] for v in library.shuffle(10)
    ] == ["ccccccccccc"]
    assert [v["id"] for v in library.videos(search="shelf")["videos"]] == []
    assert {k: library.status()[k] for k in ("videos", "hidden", "live", "filtered")} == dict(
        videos=1, hidden=1, live=0, filtered=2
    )
    assert [(c["videos"], c["hidden"]) for c in library.channels()] == [(1, 1), (0, 2)]
    catalogue.save_filters(dict(streams="all"))  # past streams too; the lengths stay
    assert library.videos()["videos"] == [] and library.status()["filtered"] == 3
    assert library.video("ccccccccccc")["id"] == "ccccccccccc"  # a link still opens
    catalogue.save_filters(dict(min_seconds=None, max_seconds=None, streams="current"))
    assert (
        sorted(v["id"] for v in library.videos()["videos"]) == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
        and library.status()["filtered"] == 0
    )


def test_filters_refuse_what_cannot_be_used_and_save_nothing():
    for bad, why in [
        (dict(min_seconds=-1), "A length must be a number of seconds, 0 or more."),
        (dict(max_seconds="long"), "A length must be a number of seconds, 0 or more."),
        (dict(min_seconds=True), "A length must be a number of seconds, 0 or more."),
        (dict(min_seconds=float("inf")), "A length must be a number of seconds, 0 or more."),
        (dict(max_seconds=float("nan")), "A length must be a number of seconds, 0 or more."),
        (dict(streams="none"), "streams must be one of current, all."),
        (dict(min_seconds=600, max_seconds=60), "The shortest length must not be longer than the longest."),
        (dict(colour="red"), "There is no filter called colour."),
        (dict(region="Britain"), "The country must be a two-letter code, such as GB, or empty."),
        (dict(region=44), "The country must be a two-letter code, such as GB, or empty."),
        (dict(languages="en"), "Languages must be a list of two- or three-letter codes, such as en."),
        (dict(languages=["English"]), "Languages must be a list of two- or three-letter codes, such as en."),
        (dict(unknown_language="maybe"), "unknown_language must be one of show, hide."),
        (dict(captions="some"), "captions must be one of any, only."),
        (dict(clips="some"), "clips must be one of show, hide."),
    ]:
        with pytest.raises(catalogue.FilterError) as e:
            catalogue.save_filters(bad)
        assert str(e.value) == why
    assert library.filters() == library.FILTERS
    catalogue.save_filters(dict(max_seconds=90.5))
    assert library.filters()["max_seconds"] == 90.5
    with db.connect() as con:
        con.execute("UPDATE meta SET value = 'not json' WHERE key = 'shown'")
    assert library.filters() == library.FILTERS  # a broken row reads as the defaults


def test_filters_by_region_language_and_captions_and_come_back():
    seed()
    with db.connect() as con:
        con.execute("UPDATE channels SET language = 'fr' WHERE id = 'UCbbbbbbbbbbbbbbbbbbbbbb'")
        con.execute(
            "UPDATE videos SET language = 'en-GB', captions = ?, regions_blocked = 'DE,GB' WHERE id = 'aaaaaaaaaaa'",
            (True,),
        )  # blocked here
        con.execute(
            "UPDATE videos SET language = 'EN', captions = ?, regions_allowed = 'US' WHERE id = 'bbbbbbbbbbb'", (False,)
        )  # plays only in the US
        con.execute(
            "UPDATE videos SET language = 'de', captions = ? WHERE id = 'ccccccccccc'", (True,)
        )  # its own over the channel's
        # ddddddddddd: no language of its own, so its channel's (fr); captions not known
    ids = lambda: sorted(v["id"] for v in library.videos()["videos"])
    assert library.languages() == [dict(code="en", videos=2), dict(code="de", videos=1), dict(code="fr", videos=1)]
    catalogue.save_filters(dict(region="gb"))
    assert library.filters()["region"] == "GB"
    assert ids() == ["ccccccccccc", "ddddddddddd"] and library.status()["filtered"] == 2
    catalogue.save_filters(dict(region="US"))
    assert len(ids()) == 4  # aaa is blocked only in DE and GB
    catalogue.save_filters(dict(region="DE"))
    assert ids() == ["ccccccccccc", "ddddddddddd"]  # not `,DE,` inside `,GB,`: whole codes only
    catalogue.save_filters(dict(region=None, languages=["EN", "fr"]))
    assert library.filters()["languages"] == ["en", "fr"]
    assert ids() == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd"]  # en-GB and EN count as en; ddd by its channel
    assert [(c["videos"], c["hidden"]) for c in library.channels()] == [(1, 1), (2, 0)]
    with db.connect() as con:
        con.execute("UPDATE channels SET language = NULL")
    assert ids() == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd"]  # not known: shown
    catalogue.save_filters(dict(unknown_language="hide"))
    assert ids() == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert library.status()["filtered"] == 2 and [(c["videos"], c["hidden"]) for c in library.channels()] == [
        (0, 2),
        (2, 0),
    ]  # ddd counted as left out, not lost
    catalogue.save_filters(dict(languages=[], captions="only"))
    assert ids() == [
        "aaaaaaaaaaa",
        "ccccccccccc",
        "ddddddddddd",
    ]  # unknown_language needs languages; captions not known: kept
    catalogue.save_filters(dict(captions="any"))
    assert len(ids()) == 4 and library.status()["filtered"] == 0


def test_a_video_refused_in_this_country_is_hidden_whatever_the_filters():
    seed()
    catalogue.mark_blocked("aaaaaaaaaaa", now="then")
    catalogue.mark_blocked("aaaaaaaaaaa", now="later")
    assert library.video("aaaaaaaaaaa")["id"] == "aaaaaaaaaaa" and "aaaaaaaaaaa" not in [
        v["id"] for v in library.videos()["videos"]
    ]
    assert {k: library.status()[k] for k in ("videos", "hidden", "filtered")} == dict(videos=3, hidden=1, filtered=0)
    with db.connect() as con:
        assert con.execute("SELECT blocked FROM videos WHERE id = 'aaaaaaaaaaa'").fetchone()[0] == "then"
    catalogue.mark_found("aaaaaaaaaaa")
    assert len(library.videos()["videos"]) == 4


def test_an_api_row_has_booleans_and_its_colours_read():
    assert library.api_row(dict(kids=1, hdr=0, captions=None, colours='{"accent": "#123456"}')) == dict(
        kids=True, hdr=False, captions=None, colours={"accent": "#123456"}
    )
    assert library.api_row(dict(colours="not json"))["colours"] is None  # a broken value reads as none
