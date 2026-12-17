"""Curated tags: a person-kept list of tag *types* (theme, occasion, franchise...), each with a colour slot, and for each type free-form
*values* folded to one key (strata_python.tags: "Dinosaurs" and "the dinosaur" are one tag; an alias list joins what folding cannot).
A tag is put on a video or on a channel; a channel's tags count for each of its videos, so tagging a show tags every episode. An item
can carry any number of values, of one type or of several, so it appears under every section it has (unlike the one channel a Plex
film is kept under).

What the watching side shows follows library.shown(), as groups.py does: a value counts, and is pictured by, only videos that are shown,
its picture a random one of them, picked anew on each read. The tables are models.py's `tag_types`, `tag_values`, `tag_aliases` and
`item_tags`; `tags` (the source's own genres and keywords, replaced on each sync) is something else and is not touched.
`tubes tag` is how a person writes them for now."""

import time

from strata_python import tags as shared

from tubes import cache, db, library
from tubes.db import Row

OWNERS = ("video", "channel")
SOURCES = ("person", "plex", "iplayer", "rule", "model")


class TagError(Exception):
    """A tag that cannot be made or found; the message says why, in a sentence."""


def _type(con: db.Connection, slug: str) -> Row:
    r = db.row(con.execute("SELECT slug, name, colour, rank FROM tag_types WHERE slug = ?", (slug,)))
    if r is None:
        raise TagError(f"There is no tag type “{slug}”: add it first (tubes tag type add NAME).")
    return r


def add_type(name: str, colour: int | None = None) -> Row:
    """Add a type (a person's act: the list is curated), or change the colour of the one of that name; returns `{slug, name, colour, rank}`."""
    try:
        slug = shared.type_slug(name)
    except shared.BadTag as e:
        raise TagError(str(e)) from e
    with db.connect() as con:
        found = db.row(con.execute("SELECT slug, name, colour, rank FROM tag_types WHERE slug = ?", (slug,)))
        if found:
            if colour is not None:
                con.execute("UPDATE tag_types SET colour = ? WHERE slug = ?", (colour % shared.COLOURS, slug))
            return _type(con, slug)
        rank = db.one(con.execute("SELECT COALESCE(MAX(rank) + 1, 0) AS n FROM tag_types"))["n"]
        con.execute(
            "INSERT INTO tag_types (slug, name, colour, rank) VALUES (?, ?, ?, ?)",
            (slug, shared.display(name), shared.colour_slot(colour, rank), rank),
        )
        return _type(con, slug)


def aliases(con: db.Connection) -> shared.Aliases:
    table: dict[str, dict[str, str]] = {}
    for r in db.rows(con.execute("SELECT type, alias, key FROM tag_aliases")):
        table.setdefault(r["type"], {})[r["alias"]] = r["key"]
    return shared.Aliases(table)


def alias(type_slug: str, text: str, means: str) -> None:
    """`text` means the value `means` within a type, from now on (what folding cannot join: xmas to christmas). Tags already on `text`
    move to it."""
    with db.connect() as con:
        _type(con, type_slug)
        try:
            a, key = shared.fold(text), shared.fold(means)
            con.execute("DELETE FROM tag_aliases WHERE type = ? AND alias = ?", (type_slug, a))
            con.execute("INSERT INTO tag_aliases (type, alias, key) VALUES (?, ?, ?)", (type_slug, a, key))
            shared.Aliases({type_slug: {r["alias"]: r["key"] for r in _pairs(con, type_slug)}})  # a loop is refused
        except shared.BadTag as e:
            raise TagError(str(e)) from e
        for r in db.rows(
            con.execute("SELECT owner, owner_id, source FROM item_tags WHERE type = ? AND key = ?", (type_slug, a))
        ):
            con.execute(
                "DELETE FROM item_tags WHERE owner = ? AND owner_id = ? AND type = ? AND key = ?",
                (r["owner"], r["owner_id"], type_slug, a),
            )
            con.execute(
                "INSERT INTO item_tags (owner, owner_id, type, key, source) SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS "
                "(SELECT 1 FROM item_tags WHERE owner = ? AND owner_id = ? AND type = ? AND key = ?)",
                (r["owner"], r["owner_id"], type_slug, key, r["source"], r["owner"], r["owner_id"], type_slug, key),
            )
        con.execute("DELETE FROM tag_values WHERE type = ? AND key = ?", (type_slug, a))


def _pairs(con: db.Connection, type_slug: str) -> list[Row]:
    return db.rows(con.execute("SELECT alias, key FROM tag_aliases WHERE type = ?", (type_slug,)))


def tag(owner: str, owner_id: str, type_slug: str, text: str, source: str = "person") -> shared.TagRef:
    """Put a value of a type on a video or a channel; the value is made if it is new. Returns the tag as it is kept (its folded key and its name)."""
    if owner not in OWNERS:
        raise TagError(f"Tags go on a video or a channel, not a {owner}.")
    if source not in SOURCES:
        raise TagError(f"A tag's source is one of {', '.join(SOURCES)}.")
    with db.connect() as con:
        _type(con, type_slug)
        table = con.execute(
            "SELECT 1 FROM videos WHERE id = ?" if owner == "video" else "SELECT 1 FROM channels WHERE id = ?",
            (owner_id,),
        )
        if table.fetchone() is None:
            raise TagError(f"The library has no {owner} {owner_id}.")
        try:
            ref = aliases(con).resolve(type_slug, text)
        except shared.BadTag as e:
            raise TagError(str(e)) from e
        con.execute(
            "INSERT INTO tag_values (type, key, name) SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM tag_values WHERE type = ? AND key = ?)",
            (ref.type, ref.key, ref.name, ref.type, ref.key),
        )
        con.execute(
            "INSERT INTO item_tags (owner, owner_id, type, key, source) SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM item_tags WHERE owner = ? AND owner_id = ? AND type = ? AND key = ?)",
            (owner, owner_id, ref.type, ref.key, source, owner, owner_id, ref.type, ref.key),
        )
        name = db.one(con.execute("SELECT name FROM tag_values WHERE type = ? AND key = ?", (ref.type, ref.key)))[
            "name"
        ]
    return shared.TagRef(ref.type, ref.key, name)


def untag(owner: str, owner_id: str, type_slug: str, text: str) -> bool:
    """Take a value off a video or a channel; True when it was there. The value stays (it may be on others); `prune` clears the unused."""
    with db.connect() as con:
        try:
            key = aliases(con).key(type_slug, text)
        except shared.BadTag as e:
            raise TagError(str(e)) from e
        return bool(
            con.execute(
                "DELETE FROM item_tags WHERE owner = ? AND owner_id = ? AND type = ? AND key = ?",
                (owner, owner_id, type_slug, key),
            ).rowcount
        )


def prune() -> int:
    """Remove the values nothing is tagged with; returns how many."""
    with db.connect() as con:
        return con.execute(
            "DELETE FROM tag_values WHERE NOT EXISTS (SELECT 1 FROM item_tags t WHERE t.type = tag_values.type AND t.key = tag_values.key)"
        ).rowcount


def types() -> list[Row]:
    """Every type in the menu's order: `[{type, name, colour, values}]` (`values`: how many it has)."""
    with db.connect() as con:
        return db.rows(
            con.execute(
                """SELECT t.slug AS type, t.name, t.colour,
                          (SELECT COUNT(*) FROM tag_values x WHERE x.type = t.slug) AS "values"
                   FROM tag_types t ORDER BY t.rank, t.slug"""
            )
        )


def for_video(video_id: str) -> list[Row]:
    """A video's tags, its channel's too: `[{type, key, name, colour}]` in the menu's order of types, a type's values by name."""
    with db.connect() as con:
        found = db.rows(
            con.execute(
                """SELECT DISTINCT t.type, t.key, x.name, y.colour, y.rank
                   FROM item_tags t JOIN videos v ON v.id = ?
                   JOIN tag_values x ON x.type = t.type AND x.key = t.key JOIN tag_types y ON y.slug = t.type
                   WHERE (t.owner = 'video' AND t.owner_id = v.id) OR (t.owner = 'channel' AND t.owner_id = v.channel_id)
                   ORDER BY y.rank, t.type, x.name""",
                (video_id,),
            )
        )
    return [{k: v for k, v in r.items() if k != "rank"} for r in found]


def ref(text: str) -> tuple[str, str]:
    """`type:key` (a URL's or a filter's tag) as the pair; TagError when it is not one."""
    try:
        return shared.parse_ref(text)
    except shared.BadTag as e:
        raise TagError(str(e)) from e


_VALUES: dict[tuple[str, str | None], tuple[float, tuple, list[Row]]] = {}
_VALUES_CEILING = 3600.0


def _stamp() -> tuple:
    """What changes when the tags or the videos do (a tag-sync, a sync, a scan): the tag and video counts and the latest channel sync."""
    with db.connect() as con:
        return (
            db.one(con.execute("SELECT COUNT(*) AS n FROM item_tags"))["n"],
            db.one(con.execute("SELECT COUNT(*) AS n FROM videos"))["n"],
            db.one(con.execute("SELECT MAX(synced) AS m FROM channels"))["m"],
        )


def values(type_slug: str, now: str | None = None, key: str | None = None) -> list[Row]:
    """`_values`, remembered until the data changes (`_stamp`) or an hour passes (a video may expire or go meanwhile): a big type takes
    about a second to count, and the random picture only needs to change now and then. A read at a given `now` (tests) is never remembered."""
    if now is not None:
        return _values(type_slug, now, key)
    at, stamp = time.monotonic(), _stamp()
    hit = _VALUES.get((type_slug, key))
    if hit and at - hit[0] < _VALUES_CEILING and hit[1] == stamp:
        return [dict(r) for r in hit[2]]
    found = _values(type_slug, None, key)
    _VALUES[(type_slug, key)] = (at, stamp, found)
    return [dict(r) for r in found]


def _values(type_slug: str, now: str | None = None, key: str | None = None) -> list[Row]:
    """The values of a type that have a video to show (or the one `key`), most videos first: `[{type, key, name, colour, items, thumbnail,
    thumbnail_item}]`. The picture is a random video of the value that has one, picked anew on each read."""
    ok, args = library.shown(now or cache.stamp())
    only, more = ("AND t.key = ?", [key]) if key is not None else ("", [])
    with db.connect() as con:
        kind = _type(con, type_slug)
        found = db.rows(
            con.execute(
                f"""SELECT * FROM ( 
                      SELECT key, name, video_id, thumbnail,
                             ROW_NUMBER() OVER (PARTITION BY key ORDER BY CASE WHEN thumbnail IS NULL THEN 1 ELSE 0 END, RANDOM()) AS place,
                             COUNT(*) OVER (PARTITION BY key) AS items
                      FROM (SELECT v.key, v.name, v.id AS video_id, v.thumbnail FROM (
                              SELECT t.key, x.name, v.id, v.thumbnail, v.channel_id, v.platform, v.gone, v.blocked, v.expires, v.live,
                                     v.duration, v.regions_allowed, v.regions_blocked, v.language
                              FROM item_tags t JOIN tag_values x ON x.type = t.type AND x.key = t.key
                              JOIN videos v ON v.id = t.owner_id WHERE t.type = ? AND t.owner = 'video' {only}
                              UNION
                              SELECT t.key, x.name, v.id, v.thumbnail, v.channel_id, v.platform, v.gone, v.blocked, v.expires, v.live,
                                     v.duration, v.regions_allowed, v.regions_blocked, v.language
                              FROM item_tags t JOIN tag_values x ON x.type = t.type AND x.key = t.key
                              JOIN videos v ON v.channel_id = t.owner_id WHERE t.type = ? AND t.owner = 'channel' {only}) v
                            LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                            WHERE {ok}) held) ranked
                    WHERE place = 1 ORDER BY items DESC, LOWER(name), key""",  # noqa: S608
                [type_slug, *more, type_slug, *more, *args],
            )
        )
    return [
        dict(
            type=type_slug,
            key=r["key"],
            name=r["name"],
            colour=kind["colour"],
            items=r["items"],
            thumbnail=r["thumbnail"],
            thumbnail_item=r["video_id"],
        )
        for r in found
    ]


def value(type_slug: str, key: str, now: str | None = None) -> Row | None:
    """One value as `values` gives it, or None. A value with every video hidden just now is still found, with none and no picture."""
    found = values(type_slug, now, key)
    if found:
        return found[0]
    with db.connect() as con:
        kind = _type(con, type_slug)
        r = db.row(con.execute("SELECT name FROM tag_values WHERE type = ? AND key = ?", (type_slug, key)))
    return (
        dict(
            type=type_slug, key=key, name=r["name"], colour=kind["colour"], items=0, thumbnail=None, thumbnail_item=None
        )
        if r
        else None
    )


def listing() -> list[Row]:
    """Every tag on every item, for a person to read: `[{owner, owner_id, type, key, name, source}]`."""
    with db.connect() as con:
        return db.rows(
            con.execute(
                """SELECT t.owner, t.owner_id, t.type, t.key, x.name, t.source FROM item_tags t
                   JOIN tag_values x ON x.type = t.type AND x.key = t.key ORDER BY t.type, t.key, t.owner, t.owner_id"""
            )
        )


def stats() -> Row:
    """What the tags amount to, for the admin page: `{videos, sources: {source: tags}, types: [{type, name, colour, values, items, videos, single, sources,
    top}]}`. `items` is what is tagged (videos and channels), `videos` the videos with one (a channel's tags counted for each of its videos), `single` the
    values only one item has (usually noise), `top` the five biggest values."""
    with db.connect() as con:
        total = db.one(con.execute("SELECT COUNT(*) AS n FROM videos"))["n"]
        sources = {
            r["source"]: r["n"]
            for r in db.rows(con.execute("SELECT source, COUNT(*) AS n FROM item_tags GROUP BY source ORDER BY source"))
        }
        out: list[Row] = []
        for t in db.rows(con.execute("SELECT slug, name, colour FROM tag_types ORDER BY rank, slug")):
            slug = t["slug"]
            counts = db.rows(
                con.execute(
                    """SELECT x.name, COUNT(*) AS items FROM item_tags i JOIN tag_values x ON x.type = i.type AND x.key = i.key
                       WHERE i.type = ? GROUP BY x.type, x.key, x.name ORDER BY items DESC, x.name""",
                    (slug,),
                )
            )
            videos = db.one(
                con.execute(
                    """SELECT COUNT(DISTINCT v.id) AS n FROM videos v JOIN item_tags i ON i.type = ?
                       AND ((i.owner = 'video' AND i.owner_id = v.id) OR (i.owner = 'channel' AND i.owner_id = v.channel_id))""",
                    (slug,),
                )
            )["n"]
            by_source = {
                r["source"]: r["n"]
                for r in db.rows(
                    con.execute(
                        "SELECT source, COUNT(*) AS n FROM item_tags WHERE type = ? GROUP BY source ORDER BY source",
                        (slug,),
                    )
                )
            }
            out.append(
                dict(
                    type=slug,
                    name=t["name"],
                    colour=t["colour"],
                    values=len(counts),
                    items=sum(c["items"] for c in counts),
                    videos=videos,
                    single=sum(1 for c in counts if c["items"] == 1),
                    sources=by_source,
                    top=[dict(name=c["name"], items=c["items"]) for c in counts[:5]],
                )
            )
    return dict(videos=total, sources=sources, types=out)
