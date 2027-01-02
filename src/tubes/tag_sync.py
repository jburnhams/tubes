"""Automatic tags from what Plex and iPlayer already say about each item, and from the groups of videos (`tubes tag-sync`). Nothing here is hand-made: the sync works out the
tags every Plex film and show and every iPlayer programme and episode should carry, drops each value too few items share (`min_items` at least, more for a type with many values: `max_values`, so
a one-film actor or a rare country never becomes a tag and nobody decides per item which values are worth keeping), and replaces the
tags an earlier sync gave (source `plex`, `iplayer` or `group`) with the result, leaving a person's or rule's tags alone.

Types (curated here, once): Genre, Topic, Studio (Plex), Network (iPlayer), Director, Cast, Country, Decade, Rating; and from the groups
(video_groups, groups.py) one type per group kind: Franchise ("show or franchise"), Activity ("activity or format"), Occasion, Topic, any other kind its
own (GROUP_TYPES), each group a value tagged on its videos with source `group`. Shows and programmes
are tagged on the channel (their episodes inherit, tagging.py); films and one-off episodes on the video."""

from collections import defaultdict
from typing import TypedDict

from strata_python import tags as shared

from tubes import db, tag_images, tagging
from tubes.db import Row

MIN_ITEMS = 1  # the least items a value may have
MAX_VALUES = 300  # a type keeps about this many values at most: its minimum rises until it fits
SOURCES = ("plex", "iplayer", "oak", "group")
TYPES = ("Genre", "Topic", "Studio", "Network", "Director", "Cast", "Country", "Decade", "Rating")
GROUP_TYPES = {
    "show or franchise": "Franchise",
    "activity or format": "Activity",
    "occasion": "Occasion",
    "topic": "Topic",
}  # a group's kind -> tag type


class Result(TypedDict):
    types: dict[str, int]  # values kept, by type
    minimums: dict[str, int]  # the minimum each type ended with
    dropped: int  # (type, value) pairs under the minimum
    tags: int
    values: int


CHANNELS = {
    "cbeebies": "CBeebies",
    "cbbc": "CBBC",
}  # iPlayer categories and labels that name a children's channel (a Network, not a genre), as each is written
ACCESS = frozenset({"signed", "audio-described"})  # categories that say how it is made accessible: a Topic, not a genre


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
               WHERE (platform = 'plex' AND kind = 'film') OR platform IN ('iplayer', 'oak')
               UNION ALL
               SELECT 'channel', id, platform, CAST(SUBSTR(published, 1, 4) AS INTEGER), network, content_rating FROM channels
               WHERE (platform = 'plex' AND kind = 'show') OR (platform IN ('iplayer', 'oak') AND kind = 'programme')"""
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
            if t["value"] in CHANNELS:
                add(r, "Network", CHANNELS[t["value"]])
            elif t["value"] in ACCESS:
                add(r, "Topic", _words(t["value"]))
            else:
                add(r, "Genre", _words(top))
                if "-" in t["value"]:
                    add(r, "Topic", _words(t["value"]))
        elif t["value"].lower() in CHANNELS:
            add(r, "Network", CHANNELS[t["value"].lower()])
        else:
            add(r, "Topic", t["value"])
    for c in db.rows(
        con.execute("SELECT owner, owner_id, role, name FROM credits WHERE role IN ('actor', 'director')")
    ):
        r = items.get((c["owner"], c["owner_id"]))
        if r is not None:
            add(r, "Cast" if c["role"] == "actor" else "Director", c["name"])
    for g in db.rows(
        con.execute(
            """SELECT g.name, g.kind, m.video_id FROM video_groups g JOIN video_group_members m ON m.group_id = g.id
               JOIN videos v ON v.id = m.video_id"""
        )
    ):
        kind = GROUP_TYPES.get((g["kind"] or "").lower()) or (g["kind"] or "Group").title()
        add({"owner": "video", "id": g["video_id"], "source": "group"}, kind, g["name"])
    return out


def minimum(sizes: list[int], floor: int, cap: int) -> int:
    """The least number of items a value of one type needs: `floor`, raised until no more than `cap` values pass it (`sizes`: each value's items)."""
    m = floor
    while sum(1 for n in sizes if n >= m) > cap:
        m += 1
    return m


def sync(min_items: int = MIN_ITEMS, apply: bool = True, max_values: int = MAX_VALUES) -> Result:
    """Work out the tags and (with `apply`) replace the earlier sync's with them. A value stays only when enough items have it: at least `min_items`,
    and for each type as many as brings its values down to `max_values`, so a type of many rare values (cast) asks more than one of few."""
    for name in TYPES:
        if apply:
            tagging.add_type(name)
    with db.connect() as con:
        aliases = tagging.aliases(con)
        found: dict[tuple[str, str], set[tuple[str, str, str]]] = defaultdict(set)
        names: dict[tuple[str, str], str] = {}
        kinds: dict[str, str] = {}  # type slug -> its name, for the types a group's kind brings
        for owner, owner_id, kind, text, source in _wanted(con):
            slug = shared.type_slug(kind)
            kinds.setdefault(slug, kind)
            try:
                ref = aliases.resolve(slug, text)
            except shared.BadTag:
                continue
            found[(ref.type, ref.key)].add((owner, owner_id, source))
            names.setdefault((ref.type, ref.key), ref.name)
        sizes: dict[str, list[int]] = defaultdict(list)
        for (kind, _key), owners in found.items():
            sizes[kind].append(len(owners))
        floors = {kind: minimum(n, min_items, max_values) for kind, n in sizes.items()}
        kept = {k: v for k, v in found.items() if len(v) >= floors[k[0]]}
        by_type: dict[str, int] = defaultdict(int)
        total = 0
        for (kind, _key), owners in kept.items():
            by_type[kind] += 1
            total += len(owners)
        result = Result(
            types=dict(by_type), minimums=floors, dropped=len(found) - len(kept), tags=total, values=len(kept)
        )
        if not apply:
            return result
        for slug in {k[0] for k in kept}:
            tagging.add_type(kinds[slug])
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
    tag_images.forget()
    tag_images.warm()
    return result
