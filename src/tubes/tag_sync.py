"""Automatic tags from what Plex and iPlayer already say about each item (`tubes tag-sync`). Nothing here is hand-made: the sync works out the
tags every Plex film and show and every iPlayer programme and episode should carry, drops each value too few items share (`min_items`, so
a one-film actor or a rare country never becomes a tag and nobody decides per item which values are worth keeping), and replaces the
tags an earlier sync gave (source `plex` or `iplayer`) with the result, leaving a person's or rule's tags alone.

Types (curated here, once): Genre, Topic, Studio (Plex), Network (iPlayer), Director, Cast, Country, Decade, Rating. Shows and programmes
are tagged on the channel (their episodes inherit, tagging.py); films and one-off episodes on the video."""

from collections import defaultdict
from typing import TypedDict

from strata_python import tags as shared

from tubes import db, tagging
from tubes.db import Row

MIN_ITEMS = 5
SOURCES = ("plex", "iplayer")
TYPES = ("Genre", "Topic", "Studio", "Network", "Director", "Cast", "Country", "Decade", "Rating")


class Result(TypedDict):
    types: dict[str, int]  # tags kept, by type
    dropped: int  # (type, value) pairs under the minimum
    tags: int
    values: int


def _words(slug: str) -> str:
    """An iPlayer category id as words: `documentaries-history` -> Documentaries History."""
    return slug.replace("-", " ").title()


def _rating(text: str | None) -> str | None:
    """`gb/PG` -> PG (the rating without its country); None for an unrated item."""
    if not text:
        return None
    return text.rsplit("/", 1)[-1].strip().upper() or None


def _decade(year: int | None) -> str | None:
    return f"{year // 10 * 10}s" if year and 1850 <= year <= 2100 else None


def _items(con: db.Connection) -> list[Row]:
    """The items to tag: `{owner, id, source, year, network, rating}`: Plex films and shows, iPlayer programmes and episodes."""
    out = db.rows(
        con.execute(
            """SELECT 'video' AS owner, id, platform, year, network, content_rating FROM videos
               WHERE (platform = 'plex' AND kind = 'film') OR platform = 'iplayer'
               UNION ALL
               SELECT 'channel', id, platform, CAST(SUBSTR(published, 1, 4) AS INTEGER), network, content_rating FROM channels
               WHERE (platform = 'plex' AND kind = 'show') OR (platform = 'iplayer' AND kind = 'programme')"""
        )
    )
    for r in out:
        r["source"] = r.pop("platform")
    return out


def _wanted(con: db.Connection) -> list[tuple[str, str, str, str, str]]:
    """Every `(owner, id, type, text, source)` the metadata gives, before the minimum."""
    items = {(r["owner"], r["id"]): r for r in _items(con)}
    out: list[tuple[str, str, str, str, str]] = []

    def add(r: Row, kind: str, text: str | None) -> None:
        if text and text.strip():
            out.append((r["owner"], r["id"], kind, text.strip(), r["source"]))

    for r in items.values():
        add(r, "Decade", _decade(r["year"]))
        add(r, "Rating", _rating(r["content_rating"]))
        add(r, "Studio" if r["source"] == "plex" else "Network", r["network"])
    for t in db.rows(
        con.execute(
            "SELECT owner, owner_id, kind, value FROM tags WHERE kind IN ('genre', 'country', 'category', 'label')"
        )
    ):
        r = items.get((t["owner"], t["owner_id"]))
        if r is None:
            continue
        if t["kind"] == "genre":
            add(r, "Genre", t["value"])
        elif t["kind"] == "country":
            add(r, "Country", t["value"])
        elif t["kind"] == "category":
            top = t["value"].split("-", 1)[0]
            add(r, "Genre", _words(top))
            if "-" in t["value"]:
                add(r, "Topic", _words(t["value"]))
        else:
            add(r, "Topic", t["value"])
    for c in db.rows(
        con.execute("SELECT owner, owner_id, role, name FROM credits WHERE role IN ('actor', 'director')")
    ):
        r = items.get((c["owner"], c["owner_id"]))
        if r is not None:
            add(r, "Cast" if c["role"] == "actor" else "Director", c["name"])
    return out


def sync(min_items: int = MIN_ITEMS, apply: bool = True) -> Result:
    """Work out the tags and (with `apply`) replace the earlier sync's with them. A value stays only when `min_items` items have it."""
    for name in TYPES:
        if apply:
            tagging.add_type(name)
    with db.connect() as con:
        aliases = tagging.aliases(con)
        found: dict[tuple[str, str], set[tuple[str, str, str]]] = defaultdict(set)
        names: dict[tuple[str, str], str] = {}
        for owner, owner_id, kind, text, source in _wanted(con):
            slug = shared.type_slug(kind)
            try:
                ref = aliases.resolve(slug, text)
            except shared.BadTag:
                continue
            found[(ref.type, ref.key)].add((owner, owner_id, source))
            names.setdefault((ref.type, ref.key), ref.name)
        kept = {k: v for k, v in found.items() if len(v) >= min_items}
        by_type: dict[str, int] = defaultdict(int)
        total = 0
        for (kind, _key), owners in kept.items():
            by_type[kind] += 1
            total += len(owners)
        result = Result(types=dict(by_type), dropped=len(found) - len(kept), tags=total, values=len(kept))
        if not apply:
            return result
        marks = ",".join("?" for _ in SOURCES)
        con.execute(f"DELETE FROM item_tags WHERE source IN ({marks})", SOURCES)  # noqa: S608
        for (kind, key), owners in kept.items():
            con.execute(
                "INSERT INTO tag_values (type, key, name) SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM tag_values WHERE type = ? AND key = ?)",
                (kind, key, names[(kind, key)], kind, key),
            )
            for owner, owner_id, source in sorted(owners):
                con.execute(
                    "INSERT INTO item_tags (owner, owner_id, type, key, source) SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS "
                    "(SELECT 1 FROM item_tags WHERE owner = ? AND owner_id = ? AND type = ? AND key = ?)",
                    (owner, owner_id, kind, key, source, owner, owner_id, kind, key),
                )
    tagging.prune()
    return result
