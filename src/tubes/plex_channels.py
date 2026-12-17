"""Channels for a Plex film library, made from what its films say: one channel per studio with enough films, then per director, per
country and per genre (a big genre split by decade) for the films no studio channel takes, and `Films: More` for the rest.

Each is a followed Plex filter (plex.py), and a film is kept under one channel only, the most specific that holds it (`plex.home_rank`:
studio over director over country over genre and decade), so the channels never overlap whatever the order they are synced in. `plan`
only works the channels out from a library's listing; `tubes plex-channels` shows it and `--apply` follows them."""

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import TypedDict

from tubes.shape import Json, arr, obj

MIN_STUDIO = 10  # films a studio needs for a channel of its own
MIN_DIRECTOR = 4
MIN_COUNTRY = 30  # a country other than the biggest (`HOME_COUNTRY`) in the library
MIN_GENRE = 20
SPLIT_GENRE = 150  # a genre with more films than this is split by decade
HOME_COUNTRY = "United States of America"
PREFIX = "Films: "
MORE = PREFIX + "More"


class Channel(TypedDict):
    title: str
    params: dict[str, str]


Plan = list[Channel]  # in the order to follow them


def _first(m: Json, key: str) -> str | None:
    """A film's first tag of one kind (its main genre, its director, its country), by name: the listing filters take names."""
    for t in arr(m.get(key)):
        name = obj(t).get("tag")
        if isinstance(name, str) and name:
            return name
    return None


def _decade(m: Json) -> int | None:
    y = m.get("year")
    return int(y) // 10 * 10 if isinstance(y, int) else None


def plan(
    films: Iterable[Json],
    min_studio: int = MIN_STUDIO,
    min_director: int = MIN_DIRECTOR,
    min_country: int = MIN_COUNTRY,
    min_genre: int = MIN_GENRE,
    split_genre: int = SPLIT_GENRE,
) -> Plan:
    """The channels to follow for these films (a library listing's items): studios, directors, countries, genres, then everything else.
    Each step counts only the films the steps before it left over, as the one-channel-per-film rule will place them."""
    left = list(films)
    out: Plan = []

    def take(title: str, params: Mapping[str, str], keep: "list[Json]") -> None:
        out.append(Channel(title=PREFIX + title, params=dict(params)))
        ids = {id(m) for m in keep}
        left[:] = [m for m in left if id(m) not in ids]

    studios = Counter(str(m["studio"]) for m in left if m.get("studio"))
    for name, n in sorted(studios.items(), key=lambda x: (-x[1], x[0])):
        if n >= min_studio:
            take(name, dict(studio=name), [m for m in left if m.get("studio") == name])

    directors = Counter(d for m in left if (d := _first(m, "Director")))
    for name, n in sorted(directors.items(), key=lambda x: (-x[1], x[0])):
        if n >= min_director:
            take(name, dict(director=name), [m for m in left if _first(m, "Director") == name])

    countries = Counter(c for m in left if (c := _first(m, "Country")) and c != HOME_COUNTRY)
    for name, n in sorted(countries.items(), key=lambda x: (-x[1], x[0])):
        if n >= min_country:
            take(name, dict(country=name), [m for m in left if _first(m, "Country") == name])

    genres = Counter(g for m in left if (g := _first(m, "Genre")))
    for name, n in sorted(genres.items(), key=lambda x: (x[1], x[0])):  # the rarer genre first: it is the more specific
        if n < min_genre:
            continue
        own = [m for m in left if _first(m, "Genre") == name]
        if n > split_genre:
            decades = Counter(_decade(m) for m in own)
            for d, k in sorted(decades.items(), key=lambda x: (x[0] is None, x[0])):
                if d is not None and k >= min_genre:
                    out.append(Channel(title=f"{PREFIX}{name} {d}s", params=dict(genre=name, decade=str(d))))
        take(name, dict(genre=name), own)
    out.append(Channel(title=MORE, params={}))
    return out
