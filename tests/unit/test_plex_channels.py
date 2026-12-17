"""plex_channels.py (the plan for a film library's channels), the specificity ranking it relies on, and `tubes plex-channels`."""

import json

import pytest

from tubes import catalogue, cli, library, plex, plex_channels

NOW = "2026-12-17T12:00:00+00:00"


def film(studio=None, director=None, country=None, genre=None, year=2015):
    def tag(name):
        return [dict(tag=name)] if name else []

    return dict(studio=studio, Director=tag(director), Country=tag(country), Genre=tag(genre), year=year)


def test_the_plan_takes_studios_then_directors_countries_and_genres_from_what_is_left():
    films = (
        [film(studio="Big Studio", director="Ann", genre="Drama")] * 3  # taken by the studio; Ann does not count them
        + [film(director="Ann", country="France", genre="Drama")] * 2
        + [film(country="France", genre="Comedy")] * 3
        + [film(country=plex_channels.HOME_COUNTRY, genre="Drama", year=2005)] * 3
        + [film(genre="Drama", year=2015)] * 4
        + [film(genre="Horror"), film(genre=None, year=None), film(studio="Tiny", director="Bo", country="Peru")]
    )
    got = plex_channels.plan(films, min_studio=3, min_director=2, min_country=3, min_genre=3, split_genre=5)
    assert [(c["title"], c["params"]) for c in got] == [
        ("Films: Big Studio", dict(studio="Big Studio")),
        ("Films: Ann", dict(director="Ann")),
        ("Films: France", dict(country="France")),
        ("Films: Drama 2000s", dict(genre="Drama", decade="2000")),
        ("Films: Drama 2010s", dict(genre="Drama", decade="2010")),
        ("Films: Drama", dict(genre="Drama")),
        ("Films: More", {}),
    ]
    assert plex_channels.plan([])[-1] == dict(title=plex_channels.MORE, params={})


def test_a_small_genre_is_left_to_more_and_a_small_decade_is_not_split():
    films = [film(genre="Drama", year=2015)] * 3 + [film(genre="Drama", year=1985)] * 2 + [film(genre="Rare")]
    got = plex_channels.plan(films, min_studio=9, min_director=9, min_country=9, min_genre=2, split_genre=3)
    assert [c["title"] for c in got] == ["Films: Drama 1980s", "Films: Drama 2010s", "Films: Drama", "Films: More"]
    assert [c["title"] for c in plex_channels.plan(films, 9, 9, 9, 6)] == ["Films: More"]


def test_home_rank_follows_how_much_a_filter_narrows():
    def src(**p):
        return json.dumps(dict(section="1", params=p))

    ranks = [
        plex.home_rank("filter", src(**p))
        for p in (
            dict(),
            dict(decade="2010"),
            dict(genre="1"),
            dict(genre="1", decade="2010"),
            dict(country="France"),
            dict(director="A"),
            dict(studio="S"),
        )
    ]
    assert ranks == sorted(set(ranks)) and plex.home_rank("show", None) > ranks[-1]
    assert (
        plex.home_rank("category", None) == 0
        and plex.home_rank("filter", "not json") == 1
        and plex.home_rank("filter", None) == 1
    )
    assert (
        plex.home_rank("filter", src(**{"year>>=": "2010", "title": "x"})) == 3
    )  # a form of a filter counts as the filter


def test_a_film_in_two_filters_lives_under_the_more_specific_whichever_syncs_last(fake_plex):
    fake_plex.film(101, "Harbour Lights", genres=("Animation",), rating="gb/U", age=5)
    broad = catalogue.add_plex_filter("1", dict(contentRating="gb/U"), "Rated", now=NOW)["channel"]["id"]
    narrow = catalogue.add_plex_filter("1", dict(genre="1"), "Animated", now=NOW)["channel"]["id"]
    catalogue.sync_channel(narrow, now=NOW)
    catalogue.sync_channel(broad, now=NOW)  # the broader one, later: the film stays
    assert [v["id"] for v in library.videos(narrow)["videos"]] == ["plex-101"]
    assert library.videos(broad)["videos"] == []
    other = catalogue.add_plex_filter("1", dict(contentRating="gb/U", title="harbour"), "Rated harbour", now=NOW)[
        "channel"
    ]["id"]
    catalogue.sync_channel(other, now=NOW)  # two keys narrow more than one, but not more than a genre
    assert [v["id"] for v in library.videos(narrow)["videos"]] == ["plex-101"]


def test_plex_channels_command_shows_the_plan_and_follows_it(fake_plex, capsys, monkeypatch):
    fake_plex.film(101, "Harbour Lights", genres=("Animation",), rating="gb/U", age=5)
    fake_plex.film(102, "Other Lights", studio="Other Pictures")
    assert cli.main(["plex-channels", "--min-studio", "1", "--min-genre", "1"]) == 0
    shown = capsys.readouterr().out
    assert "--apply follows them" in shown and "Films: Harbour Studios" in shown and "Films: More" in shown
    assert cli.main(["plex-channels", "--min-studio", "1", "--apply", "--json"]) == 0
    titles = [c["title"] for c in json.loads(capsys.readouterr().out)]
    assert titles[:2] == ["Films: Harbour Studios", "Films: Other Pictures"] and titles[-1] == "Films: More"
    # A studio is followed by its name (which a real server takes, as it does a director's or a country's; only a genre needs Plex's number
    # to match one followed by hand), so each studio's channel holds its own film and the fake would show a filter it ignored.
    assert [v["id"] for v in library.videos("plex-filter-1")["videos"]] == ["plex-101"]
    assert [v["id"] for v in library.videos("plex-filter-2")["videos"]] == ["plex-102"]
    monkeypatch.delenv("PLEX_TOKEN")
    with pytest.raises(SystemExit, match="PLEX_URL and PLEX_TOKEN"):
        cli.main(["plex-channels"])


def test_no_film_library_to_plan(fake_plex):
    with pytest.raises(SystemExit, match="no film library 2"):
        cli.main(["plex-channels", "--section", "2"])  # a TV library
