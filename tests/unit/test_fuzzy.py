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
