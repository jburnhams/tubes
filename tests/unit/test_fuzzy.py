import pytest
from library import seed

from tubes import db, fuzzy, library


@pytest.mark.parametrize(
    ("a", "b", "d"), [("vamparina", "vampirina", 1), ("teh", "the", 1), ("kitten", "sitting", 3), ("cat", "cat", 0)]
)
def test_distance(a: str, b: str, d: int) -> None:
    assert fuzzy.distance(a, b, 5) == d


def test_distance_gives_up_past_most() -> None:
    assert fuzzy.distance("kitten", "sitting", 1) == 2
    assert fuzzy.distance("a", "abcdef", 2) == 3


def test_sound() -> None:
    assert fuzzy.sound("elefant") == fuzzy.sound("elephant")
    assert fuzzy.sound("dinosor") == fuzzy.sound("dinosaur")
    assert fuzzy.sound("knight") == fuzzy.sound("nite")


def titled(*titles: str) -> None:
    """The seeded library with its titles replaced, in order."""
    seed()
    with db.connect() as con:
        for vid, title in zip(("aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd"), titles, strict=True):
            con.execute("UPDATE videos SET title = ? WHERE id = ?", (title, vid))
    fuzzy.clear()


def ids(search: str, **kw: object) -> set[str]:
    return {v["id"] for v in library.videos(search=search, **kw)["videos"]}  # type: ignore[arg-type]


@pytest.mark.parametrize("sort", [None, "recommended"])
def test_a_misspelt_word_finds_the_near_title_word(sort: str | None) -> None:
    titled("Vampirina at school", "Elephant parade", "The dinosaur dig", "Night sky")
    got = library.videos(search="vamparina", sort=sort)
    assert [v["id"] for v in got["videos"]] == ["aaaaaaaaaaa"]
    assert got["also"] == ["vampirina"] and got["did_you_mean"] is None
    assert ids("elefant", sort=sort) == {"bbbbbbbbbbb"}
    assert ids("dinosor dig", sort=sort) == {"ccccccccccc"}  # every word still has to match
    assert ids("vamparina parade", sort=sort) == set()
    assert ids("zzzzzz", sort=sort) == set()


def test_a_well_spelt_or_short_word_is_left_alone() -> None:
    titled("Vampirina at school", "Elephant parade", "The dinosaur dig", "Night sky")
    for search in ("vampirina", "vamp", "sky", "dig 2024"):
        got = library.videos(search=search)
        assert (got["also"], got["did_you_mean"]) == ([], None)


def test_a_word_with_plenty_of_hits_offers_a_far_commoner_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fuzzy, "FEW", 1)
    monkeypatch.setattr(fuzzy, "COMMONER", 3)
    titled("Vamparina", "Vampirina one", "Vampirina two", "Vampirina three")
    got = library.videos(search="vamparina show")
    assert got["did_you_mean"] == "vampirina show" and got["also"] == []
    assert library.videos(search="vamparina")["videos"][0]["id"] == "aaaaaaaaaaa"
    assert library.videos(search="vampirina")["did_you_mean"] is None


def test_the_vocabulary_is_kept_until_cleared() -> None:
    titled("Vampirina", "b", "c", "d")
    assert ids("vamparina") == {"aaaaaaaaaaa"}
    with db.connect() as con:
        con.execute("UPDATE videos SET title = 'Bluey' WHERE id = 'bbbbbbbbbbb'")
    assert ids("bluye") == set()
    fuzzy.clear()
    assert ids("bluye") == {"bbbbbbbbbbb"}


def test_a_four_letter_word_no_title_holds_may_differ_in_its_first_letter() -> None:
    titled("Goat", "b", "c", "d")
    assert ids("doat") == {"aaaaaaaaaaa"}


def test_near_words_come_from_the_list_searched_and_follow_its_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fuzzy, "FEW", 1)  # across the library the typed word has a hit, in this channel none
    titled("Vamparina", "Vamparina two", "Vampirina", "d")  # the first two are Workshop's, the others night sky's
    channel = "UCbbbbbbbbbbbbbbbbbbbbbb"
    assert ids("vamparina", channel_id=channel) == {"ccccccccccc"}
    assert library.videos(search="vampirina", channel_id="UCaaaaaaaaaaaaaaaaaaaaaa")["videos"]


def test_titles_count_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fuzzy, "FEW", 3)
    titled("Snow Snowy", "Snow snowy", "Show", "d")
    assert library.videos(search="snow")["also"] == ["show"]  # two titles, not four


def test_a_rarer_nearer_word_hides_no_commoner_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fuzzy, "FEW", 1)
    monkeypatch.setattr(fuzzy, "COMMONER", 2)
    titled("Fountains", "Mountains", "Mountain", "Mountain")
    assert library.videos(search="fountains")["did_you_mean"] == "mountain"


def test_a_near_word_is_named_once_and_never_over_nothing() -> None:
    titled("Elephant", "Elephant school", "Vampirina school", "Parade")
    assert library.videos(search="elefant elphant")["also"] == ["elephant"]
    assert library.videos(search="vamparina parade")["also"] == []


def test_a_new_near_word_is_in_the_recommended_list_once_the_words_are_read_again() -> None:
    titled("Zebra", "b", "c", "d")
    assert library.videos(search="vamparina", sort="recommended")["videos"] == []
    with db.connect() as con:
        con.execute("UPDATE videos SET title = 'Vampirina' WHERE id = 'bbbbbbbbbbb'")
    fuzzy.clear()
    assert ids("vamparina", sort="recommended") == {"bbbbbbbbbbb"}


def test_only_a_few_vocabularies_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fuzzy, "KEPT", 1)
    titled("Vampirina", "b", "c", "d")
    assert ids("vamparina") == ids("vamparina", source="youtube") == {"aaaaaaaaaaa"}
    assert len(fuzzy._KEPT) == 1  # pyright: ignore[reportPrivateUsage]


def test_a_later_cutoff_searched_first_hides_no_word_from_an_earlier_one_that_day() -> None:
    titled("Vampirina", "b", "c", "d")
    with db.connect() as con:
        con.execute("UPDATE videos SET published = '2026-03-01T16:00:00Z' WHERE id = 'aaaaaaaaaaa'")
    assert ids("vamparina", since="2026-03-01T17:00:00Z") == set()
    assert ids("vamparina", since="2026-03-01T12:00:00Z") == {"aaaaaaaaaaa"}
