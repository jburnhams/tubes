"""What is known of a programme's episodes beyond its videos: each episode's series and number, the videos that are it, and facts about it
from several sources (what it teaches, who is in it, notes for watching it together), each fact saying which source gave it.

Guides are made outside (from whatever sites know the programme) and loaded one source at a time (`load`, `tubes episodes load`):

    {"channel": "<the programme's channel id>", "also": ["<a channel with copies of its episodes>", ...],
     "source": {"key": "guide", "name": "An episode guide", "url": "https://...", "rank": 0},
     "fields": [{"field": "teaches", "label": "Teaches", "kind": "text", "filter": false, "headline": true}, ...],
     "episodes": [{"season": 1, "number": 2, "title": "...", "aliases": ["..."], "url": "https://...",
                   "facts": {"teaches": "Counting to two", "characters": ["One", "Two"]}}, ...]}

`kind` is `text` (paragraphs), `list` (several short values) or `link` (values `{"text", "url"}`). A load replaces what its source gave
before and leaves the other sources' alone; an episode is the same episode to every source by its series and number.

`link` finds each episode's videos by title, at a load and after a sync (`tubes sort`): in the programme's own channel, the video named as
the episode is; in the `also` channels, one whose title starts with that name and is about as long as that series' episodes (the
programme's, for a series it has none of), so that a clip, or several episodes joined, is not taken for it."""

import json
import re
import statistics

from tubes import cache, db, library
from tubes.db import Row
from tubes.shape import arr, obj

KINDS = ("text", "list", "link")
CLOSE = 0.2  # how far from its series' usual length, as a part of it, a copy elsewhere may be
ASIDE = re.compile(r"\([^)]*\)")  # "(aka ...)", which a title may add to the name
HANDLE = re.compile(r"(?<!\S)@\w+")


class BadFile(Exception):
    """The file to load is not one, said so a person can fix it."""


def plain(title: str) -> str:
    """A title as its words, for comparing: case, punctuation, pictures and apostrophes do not count."""
    text = title.casefold().replace("’", "").replace("'", "").replace("&", " and ")
    return " ".join(re.findall(r"[^\W_]+", text))


def _values(kind: str, given: object) -> list[tuple[str, str | None]]:
    items: list[object] = list(arr(given)) or [given]
    out: list[tuple[str, str | None]] = []
    for item in items:
        if kind == "link":
            link = obj(item)
            url = str(link.get("url") or "")
            if url.startswith(("https://", "http://", "api/")):  # `api/`: a file Tubes serves
                out.append((str(link.get("text") or url), url))
        elif item is not None and str(item).strip():
            out.append((str(item).strip(), None))
    return out


def read(text: str) -> Row:
    """A file's text as `{channel, also, source, fields, episodes}`. Raises BadFile naming what is wrong."""
    try:
        data = obj(json.loads(text))
    except ValueError as e:
        raise BadFile(f"The file is not JSON ({e}).") from None
    channel = str(data.get("channel") or "")
    source = obj(data.get("source"))
    key = str(source.get("key") or "")[:32]
    if not channel or not key:
        raise BadFile("The file names no `channel` or no `source.key`.")
    fields: dict[str, Row] = {}
    for n, item in enumerate(arr(data.get("fields"))):
        f = obj(item)
        name, kind = str(f.get("field") or "")[:32], str(f.get("kind") or "text")
        if not name or kind not in KINDS:
            raise BadFile(f"Field {n + 1} has no `field`, or a `kind` that is not one of {', '.join(KINDS)}.")
        fields[name] = dict(
            field=name,
            label=str(f.get("label") or name),
            kind=kind,
            filter=bool(f.get("filter")),
            headline=bool(f.get("headline")),
            rank=n,
        )
    rank = source.get("rank", 0)
    if type(rank) is not int:
        raise BadFile("`source.rank` is not a whole number.")
    episodes: dict[tuple[int, int], Row] = {}
    for n, item in enumerate(arr(data.get("episodes")), 1):
        e = obj(item)
        season, number, title = e.get("season"), e.get("number"), str(e.get("title") or "").strip()
        if type(season) is not int or type(number) is not int or not title:
            raise BadFile(f"Episode {n} has no `season`, `number` or `title`.")
        facts = obj(e.get("facts"))
        if unknown := sorted(set(facts) - set(fields)):
            raise BadFile(f"Episode {n} ({title}) has facts of no field: {', '.join(unknown)}.")
        episodes[season, number] = dict(
            season=season,
            number=number,
            title=title,
            aliases=[str(a) for a in arr(e.get("aliases"))],
            url=str(e["url"]) if str(e.get("url") or "").startswith(("https://", "http://")) else None,
            facts={name: _values(fields[name]["kind"], value) for name, value in facts.items()},
        )
    if not episodes:
        raise BadFile("The file has no episodes.")
    url = str(source.get("url") or "")
    return dict(
        channel=channel,
        also=[str(c) for c in arr(data.get("also"))],
        source=dict(
            key=key,
            name=str(source.get("name") or key),
            url=url if url.startswith(("https://", "http://")) else None,
            rank=rank,
        ),
        fields=list(fields.values()),
        episodes=list(episodes.values()),
    )


def load(text: str) -> Row:
    """Replace what one source says of one programme's episodes with the file's: `{episodes, facts, linked, videos}`."""
    new = read(text)
    channel, source = new["channel"], new["source"]
    facts = 0
    with db.connect() as con:
        if con.execute("SELECT 1 FROM channels WHERE id = ?", (channel,)).fetchone() is None:
            raise BadFile(f"There is no channel {channel} in the library.")
        had = con.execute("SELECT also FROM episode_guides WHERE channel_id = ?", (channel,)).fetchone()
        before = arr(json.loads(had[0])) if had else []
        also = sorted({*(str(c) for c in before), *(str(c) for c in arr(new["also"]))} - {channel})
        con.execute(
            "INSERT INTO episode_guides (channel_id, also) VALUES (?, ?) ON CONFLICT (channel_id) DO UPDATE SET also = excluded.also",
            (channel, json.dumps(also)),
        )
        con.execute(
            "DELETE FROM episode_facts WHERE source = ? AND episode_id IN (SELECT id FROM episodes WHERE channel_id = ?)",
            (source["key"], channel),
        )
        con.execute("DELETE FROM episode_fields WHERE channel_id = ? AND source = ?", (channel, source["key"]))
        con.execute("DELETE FROM episode_sources WHERE channel_id = ? AND key = ?", (channel, source["key"]))
        con.execute(
            "INSERT INTO episode_sources (channel_id, key, name, url, rank, loaded) VALUES (?, ?, ?, ?, ?, ?)",
            (channel, source["key"], source["name"], source["url"], source["rank"], cache.stamp()),
        )
        con.executemany(
            "INSERT INTO episode_fields (channel_id, source, field, label, kind, filter, headline, rank) "
            "VALUES (:channel_id, :source, :field, :label, :kind, :filter, :headline, :rank)",
            [dict(f, channel_id=channel, source=source["key"]) for f in new["fields"]],
        )
        known = {
            r[0]: json.loads(r[1])
            for r in con.execute("SELECT id, aliases FROM episodes WHERE channel_id = ?", (channel,))
        }
        for e in new["episodes"]:
            eid = f"{channel}:{e['season']}:{e['number']}"
            if eid in known:  # the first source's title stays; another's is one more name for it
                title = con.execute("SELECT title FROM episodes WHERE id = ?", (eid,)).fetchone()
                first = str(title[0]) if title else ""
                names = {*known[eid], *e["aliases"], e["title"]} - {first}
                con.execute("UPDATE episodes SET aliases = ? WHERE id = ?", (json.dumps(sorted(names)), eid))
            else:
                con.execute(
                    "INSERT INTO episodes (id, channel_id, season, number, title, aliases) VALUES (?, ?, ?, ?, ?, ?)",
                    (eid, channel, e["season"], e["number"], e["title"], json.dumps(e["aliases"])),
                )
            rows = [
                dict(e=eid, s=source["key"], f=name, r=rank, v=value, u=url)
                for name, values in e["facts"].items()
                for rank, (value, url) in enumerate(values)
            ]
            if e["url"]:  # its own page at this source: a field no file names
                rows.append(dict(e=eid, s=source["key"], f="", r=0, v=source["name"], u=e["url"]))
            con.executemany(
                "INSERT INTO episode_facts (episode_id, source, field, rank, value, url) VALUES (:e, :s, :f, :r, :v, :u)",
                rows,
            )
            facts += len(rows)
    return dict(episodes=len(new["episodes"]), facts=facts, **link(channel))


def link(channel_id: str | None = None) -> Row:
    """Find the videos of every guide's episodes (or one programme's) again: `{linked, videos}`, the episodes with a video and the links."""
    linked: set[str] = set()
    links = 0
    with db.connect() as con:
        only, args = (" WHERE channel_id = ?", (channel_id,)) if channel_id else ("", ())
        for programme, also in con.execute(f"SELECT channel_id, also FROM episode_guides{only}", args).fetchall():
            names: dict[str, str] = {}
            seasons: dict[str, int] = {}
            for eid, title, aliases, season in con.execute(
                "SELECT id, title, aliases, season FROM episodes WHERE channel_id = ?", (programme,)
            ):
                seasons[eid] = season
                names.update({plain(n): eid for n in (title, *json.loads(aliases))})
            found: set[tuple[str, str]] = set()
            lengths: dict[int, list[float]] = {}
            for vid, title, duration in con.execute(
                "SELECT id, title, duration FROM videos WHERE channel_id = ?", (programme,)
            ):
                eid = names.get(plain(title)) or names.get(plain(title.split(": ", 1)[-1]))
                if eid:
                    found.add((eid, vid))
                    if duration:
                        lengths.setdefault(seasons[eid], []).append(duration)
            others = [str(c) for c in json.loads(also)]
            if others and lengths:  # with no length to go by, a title alone would take clips for episodes
                overall = statistics.median(x for of in lengths.values() for x in of)
                usual = {season: statistics.median(of) for season, of in lengths.items()}
                for vid, title, duration in con.execute(
                    f"SELECT id, title, duration FROM videos WHERE channel_id IN ({','.join('?' * len(others))}) AND duration >= ? AND duration <= ?",
                    (*others, min(*usual.values(), overall) * (1 - CLOSE), max(*usual.values(), overall) * (1 + CLOSE)),
                ):
                    head = HANDLE.sub(" ", ASIDE.sub(" ", title.split("|")[0]))
                    if eid := names.get(plain(head)):
                        near = usual.get(seasons[eid], overall)
                        if near * (1 - CLOSE) <= duration <= near * (1 + CLOSE):
                            found.add((eid, vid))
            con.execute(
                "DELETE FROM episode_videos WHERE episode_id IN (SELECT id FROM episodes WHERE channel_id = ?)",
                (programme,),
            )
            con.executemany(
                "INSERT INTO episode_videos (episode_id, video_id) VALUES (:e, :v)",
                [dict(e=e, v=v) for e, v in sorted(found)],
            )
            linked |= {e for e, _ in found}
            links += len(found)
    return dict(linked=len(linked), videos=links)


def _facts(con: db.Connection, channel_id: str, episode_id: str) -> list[Row]:
    """An episode's facts by source (in the sources' order), then by field (in the file's)."""
    fields = {
        (r["source"], r["field"]): r
        for r in db.rows(con.execute("SELECT * FROM episode_fields WHERE channel_id = ?", (channel_id,)))
    }
    by: dict[str, dict[str, list[Row]]] = {}
    pages: dict[str, str] = {}
    for source, field, value, url in con.execute(
        "SELECT source, field, value, url FROM episode_facts WHERE episode_id = ? ORDER BY source, field, rank",
        (episode_id,),
    ):
        here = by.setdefault(source, {})
        if field:
            here.setdefault(field, []).append(dict(value=value, url=url))
        else:
            pages[source] = url
    out: list[Row] = []
    for s in db.rows(
        con.execute("SELECT * FROM episode_sources WHERE channel_id = ? ORDER BY rank, key", (channel_id,))
    ):
        if (here := by.get(s["key"])) is None:
            continue
        out.append(
            dict(
                key=s["key"],
                name=s["name"],
                url=pages.get(s["key"]) or s["url"],
                facts=[
                    dict(field=f, label=fields[s["key"], f]["label"], kind=fields[s["key"], f]["kind"], values=here[f])
                    for f in sorted(here, key=lambda f: fields[s["key"], f]["rank"])
                ],
            )
        )
    return out


def for_video(video_id: str) -> list[Row]:
    """The episodes a video is, each with what every source says of it."""
    with db.connect() as con:
        found = db.rows(
            con.execute(
                "SELECT e.id, e.channel_id, e.season, e.number, e.title FROM episode_videos x JOIN episodes e ON e.id = x.episode_id "
                "WHERE x.video_id = ? ORDER BY e.season, e.number",
                (video_id,),
            )
        )
        return [dict(e, sources=_facts(con, e["channel_id"], e["id"])) for e in found]


def guide(channel_id: str, now: str | None = None) -> Row:
    """A programme's episodes in order, `{filters, episodes}`, each with the video to watch it by (the programme's own while it is offered,
    else a copy from elsewhere; None when there is none), its headline facts and the values the guide can be narrowed by."""
    ok, args = library.whole_channel(now)
    with db.connect() as con:
        episodes = db.rows(
            con.execute(
                "SELECT id, season, number, title FROM episodes WHERE channel_id = ? ORDER BY season, number",
                (channel_id,),
            )
        )
        if not episodes:
            return dict(filters=[], episodes=[])
        watch: dict[str, Row] = {}
        for r in db.rows(
            con.execute(
                f"""SELECT x.episode_id, {library.VIDEO_COLUMNS} FROM episodes e JOIN episode_videos x ON x.episode_id = e.id
                    JOIN videos v ON v.id = x.video_id LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                    WHERE e.channel_id = ? AND {ok}
                    ORDER BY CASE WHEN v.channel_id = e.channel_id THEN 0 ELSE 1 END, COALESCE(v.views, 0) DESC, v.id""",
                (channel_id, *args),
            )
        ):
            watch.setdefault(r.pop("episode_id"), r)
        said = db.rows(
            con.execute(
                """SELECT a.episode_id, a.field, a.value, f.label, f.filter, f.headline, f.rank AS place FROM episode_facts a
                   JOIN episodes e ON e.id = a.episode_id
                   JOIN episode_fields f ON f.channel_id = e.channel_id AND f.source = a.source AND f.field = a.field
                   JOIN episode_sources s ON s.channel_id = e.channel_id AND s.key = a.source
                   WHERE e.channel_id = ? AND (f.filter = ? OR f.headline = ?) ORDER BY e.season, e.number, s.rank, s.key, f.rank, a.rank""",
                (channel_id, True, True),
            )
        )
    filters: dict[str, Row] = {}
    values: dict[str, dict[str, list[str]]] = {}
    headlines: dict[str, list[str]] = {}
    for r in said:
        if r["filter"]:
            known = filters.setdefault(r["field"], dict(field=r["field"], label=r["label"], values=dict[str, None]()))
            known["values"][r["value"]] = None
            mine = values.setdefault(r["episode_id"], {}).setdefault(r["field"], [])
            if r["value"] not in mine:
                mine.append(r["value"])
        if r["headline"]:
            headlines.setdefault(r["episode_id"], []).append(r["value"])
    return dict(
        filters=[dict(f, values=_in_order(list(f["values"]))) for f in filters.values()],
        episodes=[
            dict(
                e,
                video=watch.get(e["id"]),
                headline=" · ".join(dict.fromkeys(headlines.get(e["id"], []))),
                values=values.get(e["id"], {}),
            )
            for e in episodes
        ],
    )


def _in_order(values: list[str]) -> list[str]:
    """Numbered values ("3", "Level 3") by their number; other words as the episodes first say them, so that a guide's levels keep their course."""
    found = [re.fullmatch(r"([^\d-]*)(\d+)", v) for v in values]
    if all(found) and len({m[1] for m in found if m}) == 1:
        return sorted(values, key=lambda v: int(re.sub(r"\D", "", v)))
    return values
