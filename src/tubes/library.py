"""The video library, read side: which channels and videos there are, for the screens. They are added and kept up to date from YouTube by
catalogue.py (Admin's Library page, `tubes add`, `tubes sync`); until 2026-11 another service managed them and this module copied them
from it.

Lists are newest first and paged by a cursor after the last item (`<published>|<id>`), never an offset, so a page does not shift when a sync
adds videos.

A video YouTube no longer has (`gone`, see catalogue.recheck) is left out of every list and count, but `video(id)` still finds it, so a link
to it (or its cached copy) still opens. So is a stream that is live now or scheduled (`live`, see catalogue.py's notes); a past one is
shown, and rechecked daily in case its recording goes. An
iPlayer episode is left out the same way once it is gone from the programme's list or its `expires` has passed, except while its copy is
ready in the cache: one already fetched stays watchable until the cache evicts it.

On top of that, Admin's Settings page chooses which of the rest the watching side shows (`filters`, kept in `meta` under 'shown', so in the
database for every server that reads it): a shortest and a longest length (a video whose length is not known is kept), whether past
streams and premieres are shown too, the country the server watches from (a video YouTube says does not play there is left out), which
spoken languages are shown (a video's own, else its channel's; one neither says is kept unless Admin hides those too), and whether only
videos with captions are shown.

A video whose fetch YouTube refused as not available in this country (`blocked`, catalogue.mark_blocked) is left out like a gone one,
whatever the filters say: it cannot be played here. They only narrow the lists; nothing is changed or deleted, so changing them back brings the videos back.

`now` (an ISO string, default the present) is what `expires` is compared with."""

import datetime
import json
from collections.abc import Mapping
from typing import Any

from strata_python import keyset
from strata_python.keyset import Way

from tubes import db, fuzzy, metadata, recommended, youtube
from tubes.db import Row
from tubes.shape import obj

VIDEO_COLUMNS = """v.id, v.platform, v.channel_id, c.title AS channel, v.title, v.published, v.duration, v.thumbnail, v.views,
                   k.state AS cache_state, k.bytes AS cache_bytes, v.gone, v.live, v.expires, v.series, v.episode,
                   v.kind, v.year, v.season, v.network, v.content_rating, v.min_age, v.kids, v.width, v.height, v.hdr"""
DETAIL_COLUMNS = "v.description, v.tagline, v.colours, v.language, v.captions, v.definition, v.likes, v.comments"  # what one video's page shows too (`video`)
AVAILABLE = "((v.gone IS NULL AND v.blocked IS NULL AND (v.expires IS NULL OR v.expires > ?)) OR (v.platform = 'iplayer' AND COALESCE(k.state, '') = 'ready'))"
# still offered (one `now` argument; needs the copies joined as k): not gone, not refused as blocked in this country, not expired from iPlayer unless cached
STREAMING = "(v.gone IS NULL AND v.blocked IS NULL AND v.live IN ('live', 'upcoming'))"  # a stream live now or scheduled: cannot be played, so never shown
NOT_STREAMING = "COALESCE(v.live, '') NOT IN ('live', 'upcoming')"

FILTERS = dict(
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
# streams: 'current' hides those live now or scheduled (they cannot be played); 'all' hides past streams and premieres too
# region: the country the server watches from (`GB`); a video YouTube says does not play there is left out. None: not checked
# languages: base language codes (`en`) a video's spoken language must be one of (`en-GB` counts as `en`); empty: every language
# unknown_language: 'show' or 'hide' a video whose language neither it nor its channel says (only with `languages` chosen)
# clips, promos: 'show', or 'hide' the videos known to be one (extents.py); a video nothing is known of is shown, and so is every one on its channel's own page (whole_channel)
# captions: 'any', or 'only' those with captions the uploader added (a video it is not known for, such as an iPlayer episode, is kept)
STREAMS = ("current", "all")
CHOICES = dict(
    streams=STREAMS,
    unknown_language=("show", "hide"),
    captions=("any", "only"),
    clips=("show", "hide"),
    promos=("show", "hide"),
)
LANGUAGE = "COALESCE(LOWER(COALESCE(v.language, c.language)), '')"  # a video's spoken language, else its channel's, '' when neither says (never NULL, so NOT works; needs the channels joined as c)


def filters() -> Row:
    """Which videos the watching side shows, as Admin set them (FILTERS, None: no limit)."""
    with db.connect() as con:
        row = con.execute("SELECT value FROM meta WHERE key = 'shown'").fetchone()
    try:
        saved = obj(json.loads(row[0])) if row and row[0] else {}
    except ValueError:
        saved = {}
    return {k: saved.get(k, v) for k, v in FILTERS.items()}


def _chosen(f: Mapping[str, Any]) -> tuple[str, list[Any]]:
    """The SQL (and its arguments) for what `f` leaves in, never NULL so NOT works. Needs the channels joined as c."""
    parts: list[str] = []
    args: list[Any] = []
    if f["streams"] == "all":
        parts.append("v.live IS NULL")
    if f["min_seconds"] is not None:
        parts.append("(v.duration IS NULL OR v.duration >= ?)")
        args.append(f["min_seconds"])
    if f["max_seconds"] is not None:
        parts.append("(v.duration IS NULL OR v.duration <= ?)")
        args.append(f["max_seconds"])
    if f.get("region"):  # the lists are comma-separated codes: wrapped in commas, `,GB,` is found only as a whole code
        parts.append("(v.regions_allowed IS NULL OR (',' || v.regions_allowed || ',') LIKE ?)")
        args.append(f"%,{f['region']},%")
        parts.append("(v.regions_blocked IS NULL OR (',' || v.regions_blocked || ',') NOT LIKE ?)")
        args.append(f"%,{f['region']},%")
    if f.get("languages"):
        each: list[str] = []
        for code in f["languages"]:
            each.append(f"{LANGUAGE} = ? OR {LANGUAGE} LIKE ?")
            args += [code, code + "-%"]
        if f.get("unknown_language", "show") == "show":
            each.append(f"{LANGUAGE} = ''")
        parts.append("(" + " OR ".join(each) + ")")
    if f.get("captions") == "only":
        parts.append("(v.captions IS NULL OR v.captions = ?)")
        args.append(True)
    hidden = [extent for extent, k in (("clip", "clips"), ("promo", "promos")) if f.get(k) == "hide"]
    if hidden:  # never NULL: both ids are always there; one set, read once, where a join would touch every list's SQL
        parts.append(
            f"v.id NOT IN (SELECT e.video_id FROM video_extents e WHERE e.extent IN ({', '.join('?' * len(hidden))}))"
        )
        args += hidden
    return ("(" + " AND ".join(parts) + ")" if parts else "(1 = 1)"), args


def languages(now: str | None = None) -> list[Row]:
    """The spoken languages of the videos the library offers (before Admin's filters), as base codes with how many videos each: `[{code,
    videos}]`, most first, with `code` None for those whose language is not known. What Settings offers to choose from."""
    with db.connect() as con:
        rows = con.execute(
            f"""SELECT {LANGUAGE}, COUNT(*) FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                               WHERE {AVAILABLE} AND {NOT_STREAMING} GROUP BY {LANGUAGE}""",
            [_now(now)],
        ).fetchall()
    counts: dict[str | None, int] = {}
    for code, n in rows:
        base = code.split("-")[0] or None
        counts[base] = counts.get(base, 0) + n
    return [dict(code=c, videos=n) for c, n in sorted(counts.items(), key=lambda x: (-x[1], x[0] or ""))]


def shown(now: str | None = None, f: Mapping[str, Any] | None = None) -> tuple[str, list[Any]]:
    """What the lists show, as SQL and its arguments (needs the copies joined as k and the channels as c): still offered, not a stream live now or scheduled, and
    let through by Admin's filters. Never NULL, so NOT works."""
    chosen, args = _chosen(f or filters())
    return f"({AVAILABLE} AND {NOT_STREAMING} AND {chosen})", [_now(now), *args]


def whole_channel(now: str | None = None) -> tuple[str, list[Any]]:
    """What a channel's own page lists, as `shown` gives it: the clips and promos too, which Admin may leave out of every other list. Someone who
    opened the channel came for all of it, and some channels publish little else."""
    return shown(now, dict(filters(), clips="show", promos="show"))


CHANNEL_COLUMNS = """c.id, c.platform, c.title, c.handle, c.thumbnail, c.synced, c.published, c.country, c.subscribers, c.total_videos, c.views, c.complete, c.follow,
                     c.added, c.sync_token IS NOT NULL AS resumable, c.kind, c.tagline, c.network, c.content_rating, c.min_age, c.kids, c.colours"""


def _now(now: str | None = None) -> str:
    return now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def status(now: str | None = None) -> Row:
    """`{synced, channels, videos, hidden, live, filtered, configured}`: when every followed channel was last synced (None: never), what the
    library holds (videos that can be watched; those hidden because YouTube no longer has them or iPlayer no longer offers them; streams live
    now or scheduled, hidden until they end; and those Admin's filters leave out), and whether the YouTube key is in the environment
    (without it nothing can be added or synced from YouTube)."""
    sql, args = shown(now)
    chosen, chosen_args = _chosen(filters())
    with db.connect() as con:
        synced = con.execute("SELECT value FROM meta WHERE key = 'library_synced'").fetchone()
        counts = con.execute(
            f"""SELECT (SELECT COUNT(*) FROM channels), COUNT(v.id), COALESCE(SUM(CASE WHEN {sql} THEN 1 ELSE 0 END), 0),
                                        COALESCE(SUM(CASE WHEN {STREAMING} THEN 1 ELSE 0 END), 0),
                                        COALESCE(SUM(CASE WHEN {AVAILABLE} AND {NOT_STREAMING} AND NOT {chosen} THEN 1 ELSE 0 END), 0)
                                 FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id""",
            [*args, _now(now), *chosen_args],
        ).one()
    channel_count, total, videos_, live, filtered = counts
    return dict(
        synced=synced[0] if synced else None,
        channels=channel_count,
        videos=videos_,
        hidden=total - videos_ - live - filtered,
        live=live,
        filtered=filtered,
        configured=youtube.configured(),
    )


def channels(now: str | None = None) -> list[Row]:
    """Every channel with how many videos it has here to watch, how many are hidden (gone, streams not over yet, expired from iPlayer, or
    left out by Admin's filters) and its newest one's date, by title."""
    ok, args = whole_channel(now)  # as its page lists them
    with db.connect() as con:
        rows = db.rows(
            con.execute(
                f"""SELECT {CHANNEL_COLUMNS}, COALESCE(SUM(CASE WHEN v.id IS NOT NULL AND {ok} THEN 1 ELSE 0 END), 0) AS videos,
                                       COALESCE(SUM(CASE WHEN v.id IS NOT NULL AND NOT {ok} THEN 1 ELSE 0 END), 0) AS hidden,
                                       MAX(CASE WHEN v.id IS NOT NULL AND {ok} THEN v.published END) AS latest
                                       FROM channels c LEFT JOIN videos v ON v.channel_id = c.id LEFT JOIN copies k ON k.video_id = v.id
                                       GROUP BY c.id ORDER BY LOWER(c.title), c.id""",
                args * 3,
            )
        )
    for r in rows:
        api_row(r)
        r.update(
            complete=bool(r["complete"]), follow=bool(r["follow"]), resumable=bool(r["resumable"])
        )  # SQLite answers 0 and 1
    return rows


def api_row(r: Row) -> Row:
    """A row as the API gives it: true and false (not 1 and 0) on SQLite too, and `colours` read from its JSON."""
    for k in ("kids", "hdr", "captions"):
        if r.get(k) is not None:
            r[k] = bool(r[k])  # SQLite answers 0 and 1
    if r.get("colours"):
        try:
            r["colours"] = json.loads(r["colours"])
        except ValueError:
            r["colours"] = None
    return r


def channel(channel_id: str) -> Row | None:
    """One channel as `channels` lists it, with its description and every metadata table (`meta`, metadata.get), or None."""
    c = next((c for c in channels() if c["id"] == channel_id), None)
    if c is None:
        return None
    with db.connect() as con:
        c["description"] = (
            con.execute("SELECT description FROM channels WHERE id = ?", (channel_id,)).fetchone() or [None]
        )[0]
    return dict(c, meta=metadata.get("channel", channel_id))


def cursor(v: Mapping[str, Any]) -> str:
    """The cursor that asks for the videos after this one."""
    return f"{v['published']}|{v['id']}"


LENGTHS: dict[str, tuple[int, int | None]] = {
    "short": (0, 240),
    "medium": (240, 1200),
    "long": (1200, None),
}  # seconds: under 4 min, 4 to 20, 20 and over


SORTS: dict[
    str, tuple[str, Way]
] = {  # name: (the sort key as SQL on the alias `{}`, direction); unknown views or length go last both ways
    "new": ("{}.published", "DESC"),
    "old": ("{}.published", "ASC"),
    "views": ("COALESCE({}.views, -1)", "DESC"),
    "longest": ("COALESCE({}.duration, -1)", "DESC"),
    "shortest": ("COALESCE({}.duration, 1e12)", "ASC"),
}
RECOMMENDED = "recommended"  # the other sort: by what is likely to appeal (recommended.py), with how close a title is to the words searched for
TAGGED = (
    "(v.id IN (SELECT owner_id FROM item_tags WHERE owner = 'video' AND type = ? AND key = ?) "
    "OR v.channel_id IN (SELECT owner_id FROM item_tags WHERE owner = 'channel' AND type = ? AND key = ?))"
)  # the videos a tag holds, tagged themselves or through their channel (tagging.py)
SOURCES = ("youtube", "iplayer", "plex")
KINDS = ("video", "episode", "film")


def videos(
    channel_id: str | None = None,
    search: str | None = None,
    after: str | None = None,
    limit: int = 24,
    now: str | None = None,
    group_id: int | None = None,
    source: str | None = None,
    length: str | None = None,
    since: str | None = None,
    sort: str | None = None,
    kind: str | None = None,
    language: str | None = None,
    captions: bool = False,
    hd: bool = False,
    watched: str | None = None,
    saved: bool = False,
    tag: tuple[str, str] | None = None,
    draw: bool = True,
) -> Row:
    """One page of videos, newest first: `{videos, has_more, also, did_you_mean}`. `search` matches words in the title, in any order (a word
    few titles hold also matches the title words near it, named in `also`; fuzzy.py); `after` is a cursor (the
    last video's `published|id`, whatever the sort: a sort other than new reads the key from the video). A channel's videos (`channel_id`) are
    all of them, clips and promos too (whole_channel). `group_id` keeps to a group's videos (groups.py), those that represent it best first
    (unless a `sort` is chosen), so the ones that may picture it are at the top; a cursor then says which video to read on from (its place is
    its score), and one that has left the group ends the list.

    The search page narrows by `source` (SOURCES), `length` (LENGTHS; a video of unknown length is in none), `since` (an ISO time: uploaded at or
    after it), `kind` (KINDS), `language` (a base code, `en`: `en-GB` counts, as in the Admin filter; a video without one takes its channel's),
    `captions` (the uploader added them), `hd` (720 lines or more), `watched` (`unseen`: never played to the end; `seen`: played to the end) and
    `saved` (a copy is kept here, ready to play at once), `tag` (a curated tag, `(type, key)`: the videos tagged, or whose channel is; tagging.py);
    and orders by `sort`: one of SORTS, or RECOMMENDED (recommended.py's order, a search's close matches counted in; the cursor's id says which video
    to read on after, in a ranking kept until something is watched (recommended.kept), so that the pages of one scroll agree). A page shown to the person is drawn through the shared
    engine (upnext.draw_list) and counts as shown; `draw` False reads the plain order, for the code that only needs the top (prefetch, Up next's pool)."""
    ok, args = whole_channel(now) if channel_id else shown(now)
    where = [ok]
    if channel_id:
        where.append("v.channel_id = ?")
        args.append(channel_id)
    if group_id is not None:
        where.append("m.group_id = ?")
        args.append(group_id)
    if source in SOURCES:
        where.append("v.platform = ?")
        args.append(source)
    if length in LENGTHS:
        low, high = LENGTHS[length]
        where.append("v.duration >= ?")
        args.append(low)
        if high is not None:
            where.append("v.duration < ?")
            args.append(high)
    since_at = None
    if since:
        where.append("v.published >= ?")
        since_at = len(args)
        args.append(since)
    if kind in KINDS:
        where.append("v.kind = ?")
        args.append(kind)
    if language:
        where.append(f"({LANGUAGE} = ? OR {LANGUAGE} LIKE ?)")
        args += [language, language + "-%"]
    if captions:
        where.append("v.captions = ?")
        args.append(True)
    if hd:
        where.append("v.height >= 720")
    if watched in ("unseen", "seen"):
        done = "v.id IN (SELECT p.video_id FROM plays p WHERE p.outcome = 'full')"
        where.append(done if watched == "seen" else f"NOT {done}")
    if saved:
        where.append("k.state = 'ready'")
    if tag:
        where.append(TAGGED)
        args += [*tag, *tag]
    grouped = "JOIN video_group_members m ON m.video_id = v.id" if group_id is not None else ""
    listed = (
        channel_id,
        group_id,
        source,
        length,
        since and since[:10],
        kind,
        language,
        captions,
        hd,
        watched,
        saved,
        tag,
    )
    fuzzed = fuzzy.expand(
        search or "",
        (listed, json.dumps(filters(), sort_keys=True)) if search else None,
        # read, if at all, before the words are added to `where`; from the start of the cutoff's day, as the words are kept by day
        lambda: _titles(grouped, where, [a[:10] if i == since_at else a for i, a in enumerate(args)]),
    )
    for variants in fuzzed.words:
        where.append("(" + " OR ".join(["LOWER(v.title) LIKE LOWER(?) ESCAPE '\\'"] * len(variants)) + ")")
        args += ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in variants]
    if sort == RECOMMENDED:
        names = (
            channel_id,
            search,
            group_id,
            source,
            length,
            since,
            kind,
            language,
            captions,
            hd,
            watched,
            saved,
            tag,
            tuple(map(tuple, fuzzed.words)),  # a new near word is a different list
            now,
            json.dumps(filters(), sort_keys=True),  # what Admin shows: a changed filter is a different list
        )
        from tubes import upnext  # here: upnext reads library

        searching = any((search, source, length, since, kind, language, captions, hd, watched, saved))
        surface = upnext.list_surface(channel_id, group_id, tag, searching)
        scoring, scoring_args = whole_channel(
            now
        )  # everything any list may hold: one table of scores, made ahead (nightly, on a watch)
        table_key = (recommended.TABLE, names[-1]) if now is None else (recommended.TABLE, now, names[-1])

        def make() -> recommended.Ranked:
            # the table is read here, not before: a ranking made again after a watch must use the table made again too
            table = recommended.kept(
                table_key, lambda: recommended.scores_of(_candidates("", [scoring], scoring_args), now)
            )
            return recommended.ranking(_candidates(grouped, where, args), search and fuzzed.ranked, now, table)

        plain = recommended.kept(names, make)  # kept plain: a visit draws from it
        rank = plain.ids
        if draw and not after:
            rank = _visit_order(names, plain, surface, limit, now)
        elif draw and after:
            shown_order = recommended.visit(
                names
            )  # the pages after the first read on in the order the first was shown in
            if shown_order and after.rpartition("|")[2] in shown_order:
                rank = shown_order
        page = _page(rank, after, limit, now)
        return {**page, **_meant(fuzzed, page["videos"], after)}
    key, way = SORTS.get(sort or "", SORTS["new"]) if sort else ("", "ASC")
    if after:
        published, _, vid = after.rpartition("|")
        if group_id is not None and not sort:
            place = "(SELECT a.score FROM video_group_members a WHERE a.group_id = ? AND a.video_id = ?)"
            where.append(f"(m.score < {place} OR (m.score = {place} AND v.id > ?))")
            args += [group_id, vid, group_id, vid, vid]
        elif sort and sort != "new":
            condition, more = keyset.after(key, way, vid, table="videos", row="v")
            where.append(condition)
            args += more
        else:
            where.append("(v.published < ? OR (v.published = ? AND v.id < ?))")
            args += [published, published, vid]
    if sort:
        order = keyset.order_by(key, way, row="v")  # as groups.py ranks them when no sort is chosen
    else:
        order = "m.score DESC, v.id" if group_id is not None else "v.published DESC, v.id DESC"
    sql = f"""SELECT {VIDEO_COLUMNS} FROM videos v {grouped} LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
              WHERE {" AND ".join(where)} ORDER BY {order} LIMIT ?"""
    with db.connect() as con:
        rows = [api_row(r) for r in db.rows(con.execute(sql, [*args, limit + 1]))]
    return dict(videos=rows[:limit], has_more=len(rows) > limit, **_meant(fuzzed, rows, after))


def _titles(grouped: str, where: list[str], args: list[Any]) -> list[str]:
    """The titles a list holds, for the words a search of it may have meant (fuzzy.py)."""
    sql = f"""SELECT v.title FROM videos v {grouped} LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
              WHERE {" AND ".join(where)}"""
    with db.connect() as con:
        return [str(r["title"] or "") for r in db.rows(con.execute(sql, args))]


def _meant(fuzzed: fuzzy.Fuzzed, found: list[Row], after: str | None) -> Row:
    """What a page says of a search's near words; none are named over a search that found nothing."""
    return dict(also=fuzzed.also if found or after else [], did_you_mean=fuzzed.did_you_mean)


def _candidates(grouped: str, where: list[str], args: list[Any]) -> list[Row]:
    """Every video a list holds, as little of each as ranking needs."""
    sql = f"""SELECT v.id, v.channel_id, v.published, v.title, v.duration, v.views, v.language FROM videos v {grouped} LEFT JOIN channels c ON c.id = v.channel_id
              LEFT JOIN copies k ON k.video_id = v.id WHERE {" AND ".join(where)}"""
    with db.connect() as con:
        return db.rows(con.execute(sql, args))


def _visit_order(key: object, plain: recommended.Ranked, surface: str, size: int, now: str | None) -> list[str]:
    """What a visit to a list is shown: Home leaves out what was already played (they follow the rest), then the top is drawn through the shared engine
    (upnext.draw_list) and counts as shown. Quick: the scores are kept with the ranking. The order is kept for the pages that follow."""
    from tubes import upnext  # here: upnext reads library

    ordered, after_all = plain.ids, []
    if surface == "home":  # what was played is not drawn at all: it follows the rest
        played = recommended.started()
        ordered = [v for v in plain.ids if v not in played]
        after_all = [v for v in plain.ids if v in played]
    drawn = upnext.draw_list(surface, size, now)(ordered, plain.scores, plain.groups) + after_all
    return recommended.visit(key, drawn) or drawn


def _page(rank: list[str], after: str | None, limit: int, now: str | None = None) -> Row:
    """`limit` videos of a ranking (ids, best first) after the video the cursor names: `{videos, has_more}`; a cursor whose video is not in it
    (it was filtered out, or the ranking is a newer one) starts from the top. A video the lists no longer show (it went within the ranking's
    TTL) is passed over, the page filled from further down."""
    at = 0
    if after:
        vid = after.rpartition("|")[2]
        at = rank.index(vid) + 1 if vid in rank else 0
    out: list[Row] = []
    while at < len(rank) and len(out) < limit:
        ids = rank[at : at + limit - len(out)]
        at += len(ids)
        out += by_ids(ids, now, shown_only=True)
    return dict(videos=out, has_more=at < len(rank))


def by_ids(ids: list[str], now: str | None = None, shown_only: bool = False) -> list[Row]:
    """These videos as the lists give them, in this order; with `shown_only`, only those the lists show (the others are left out)."""
    if not ids:
        return []
    ok, args = shown(now) if shown_only else ("(1 = 1)", [])
    with db.connect() as con:
        found = {
            r["id"]: api_row(r)
            for r in db.rows(
                con.execute(
                    f"""SELECT {VIDEO_COLUMNS} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                        WHERE {ok} AND v.id IN ({", ".join("?" * len(ids))})""",
                    [*args, *ids],
                )
            )
        }
    return [found[i] for i in ids if i in found]


def shuffle(count: int = 24, channel_id: str | None = None, now: str | None = None) -> list[Row]:
    """`count` videos picked at random (from one channel, if given), for a page that offers something different on every visit."""
    ok, args = shown(now)
    where, args = (f"WHERE {ok} AND v.channel_id = ?", [*args, channel_id]) if channel_id else (f"WHERE {ok}", args)
    with db.connect() as con:
        return [
            api_row(r)
            for r in db.rows(
                con.execute(
                    f"SELECT {VIDEO_COLUMNS} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id {where} ORDER BY RANDOM() LIMIT ?",
                    [*args, count],
                )
            )
        ]


def video(video_id: str, meta: bool = False) -> Row | None:
    """One video with its channel's title and its copy's state, or None when the library has no such video; with `meta`, also its
    description and the rest of its page (DETAIL_COLUMNS) and every metadata table (`meta`, metadata.get)."""
    with db.connect() as con:
        r = db.row(
            con.execute(
                f"SELECT {VIDEO_COLUMNS}{', ' + DETAIL_COLUMNS if meta else ''} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id WHERE v.id = ?",
                (video_id,),
            )
        )
    if r is None:
        return None
    api_row(r)
    if meta:
        r["meta"] = metadata.get("video", video_id)
    return r
