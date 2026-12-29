"""What is watched here: each play, where it was started from and how much of it was seen, and each visit to a channel's page. It is what
Continue watching is made from, and kept so that later work can learn what is worth suggesting (a click that ends after a few seconds says
something different from one watched to the end).

A play starts when the watch page opens (`start`, from POST /api/videos/{id}/play): the row says where the click came from (`source`, one of
SOURCES: the home grid, Continue watching, a channel's page, a group's page, a search, Up next, or `link` for an address typed, reloaded or shared), which
one (`detail`: the channel's or group's id, the search words, the video Up next was beside) and the video's place in that list (`rank`, from 0). While
it plays the page reports how it is going (`report`, from POST /api/plays/{id}): the running time, where the player is, and how many
seconds have been seen, each second counted once (going back over a part does not add to it; a part skipped as a sponsor read or an intro
counts as seen, so a video whose skipped parts make up a tenth of it can still be watched in full). From those, `outcome`:

  none     nothing seen yet (the fetch failed, or the page was left before the picture started)
  short    under PARTIAL of it (a tenth) seen, or under SHORT_SECONDS when the running time is not known: a look, then away
  partial  more than that, but under FULL
  full     FULL (90%) and more of it seen

The page reports every few seconds while it plays, when it pauses or ends, and as it is left, so a closed tab loses a few seconds at most.
A report only moves `watched` up: a late report from a page that knew less cannot undo a fuller one.

Continue watching (`unfinished`) is the videos with a partial play in the last CONTINUE_DAYS and no full play since (nor one that stopped
in the last tenth: a video watched in two halves is two partial plays, and finished), most recently played
first, each with where it stopped; a new play of one picks up there (`start` returns `resume`). Shorter plays after the partial one do not
take it off the list, and their position is where it picks up. Only videos the watching side shows (library.shown) are offered.

Channel views (`channel_view`) are one row per visit to a channel's page with where the visit came from (the rail, the Channels page, the
chips on Home, a video's card on one of the lists above, the watch page).

The imported histories (history.py) are kept apart: they say what was watched on YouTube, never how much, and they feed the channel
suggestions, which list only channels the library does not follow yet."""

import datetime
from typing import Any

from tubes import db, library, recommended, upnext
from tubes.db import Row

FULL = 0.9
PARTIAL = 0.1
SHORT_SECONDS = 60
CONTINUE_DAYS = 30
CONTINUE_LIMIT = 12
LAST_WATCHED = 10  # how many of the last watched videos Home's "Similar to last watched" is like
SOURCES = (
    "home",
    "continue",
    "channel",
    "search",
    "up_next",
    "similar",
    "watch",
    "rail",
    "chips",
    "channels",
    "group",
    "link",
)
OUTCOMES = ("none", "short", "partial", "full")
DETAIL_MAX = 200
RESUME_MIN = 10  # seconds: a play stopped before this starts again from the beginning


class NotFound(Exception):
    pass


def _now(now: str | None = None) -> str:
    return now or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _source(source: str | None) -> str:
    """A known source name, `link` when none was given, `other` for a name this server does not know (a newer page, say)."""
    if not source:
        return "link"
    return source if source in SOURCES else "other"


def _detail(detail: object) -> str | None:
    return str(detail)[:DETAIL_MAX] if detail not in (None, "") else None


def outcome(watched: float | None, length: float | None) -> str:
    """none, short, partial or full: how much of a video `watched` seconds of it is (see the module's notes)."""
    if not watched or watched <= 0:
        return "none"
    if not length or length <= 0:
        return "short" if watched < SHORT_SECONDS else "partial"
    share = watched / length
    return "full" if share >= FULL else "partial" if share >= PARTIAL else "short"


def resume(video_id: str, now: str | None = None) -> float | None:
    """Where a new play of this video picks up: the last position of its latest play since a partial one in the last CONTINUE_DAYS, if no
    full play came after; None when it starts from the beginning (as it does when that position is under RESUME_MIN or in the last tenth)."""
    found = _unfinished(now, video_id=video_id)
    if not found or found[0]["position"] is None:
        return None
    position, length = found[0]["position"], found[0]["length"]
    if position < RESUME_MIN or (length and position >= length * FULL):
        return None  # hardly started, or as good as over: from the start
    return position


def start(
    video_id: str,
    now: str | None = None,
    source: str | None = None,
    detail: object = None,
    rank: object = None,
    cached: str | None = None,
) -> Row:
    """Record a play: `{play_id, resume}`, `resume` being where it picks up (None: from the start)."""
    now = _now(now)
    picks_up = resume(video_id, now)
    rank = rank if isinstance(rank, int) and rank >= 0 else None
    with db.connect() as con:
        play_id = con.execute(
            "INSERT INTO plays (video_id, at, source, detail, rank, outcome, cached) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (video_id, now, _source(source), _detail(detail), rank, "none", cached),
        ).scalar_one()
    upnext.played(play_id, video_id, now)
    return dict(play_id=play_id, resume=picks_up)


def report(
    play_id: int,
    position: float | None = None,
    watched: float | None = None,
    length: float | None = None,
    now: str | None = None,
) -> Row:
    """How a play is going, as its page sees it: `{play_id, video_id, watched, position, length, outcome}`. NotFound for no such play."""
    now = _now(now)
    with db.connect() as con:
        r = db.row(
            con.execute(
                "SELECT p.video_id, p.watched, p.length, p.position, p.outcome, v.duration FROM plays p LEFT JOIN videos v ON v.id = p.video_id WHERE p.id = ?",
                (play_id,),
            )
        )
        if r is None:
            raise NotFound(f"There is no play {play_id}.")
        length = (
            length if length and length > 0 else r["length"] or r["duration"] or None
        )  # the player's own figure, else the library's
        seen = max(r["watched"] or 0.0, watched or 0.0)
        if length:
            seen = min(seen, length)
        position = position if position is not None and position >= 0 else r["position"]
        result = outcome(seen, length)
        con.execute(
            "UPDATE plays SET watched = ?, position = ?, length = ?, outcome = ?, updated = ? WHERE id = ?",
            (seen, position, length, result, now, play_id),
        )
    if result in ("partial", "full") and r["outcome"] not in ("partial", "full"):
        upnext.refresh_later()  # a video newly counts as watched: Home's "Similar to last watched" is made again
        recommended.changed()  # and every kept Recommended ranking is made again
    return dict(play_id=play_id, video_id=r["video_id"], watched=seen, position=position, length=length, outcome=result)


def _unfinished(now: str | None = None, video_id: str | None = None) -> list[Row]:
    """`[{video_id, position, length, at}]`: what Continue watching offers (see the module's notes), most recently played first."""
    now = _now(now)
    since = (datetime.datetime.fromisoformat(now) - datetime.timedelta(days=CONTINUE_DAYS)).isoformat(
        timespec="seconds"
    )
    sql = "SELECT video_id, at, outcome, position, length FROM plays WHERE at >= ? AND outcome IS NOT NULL"
    args: list[Any] = [since]
    if video_id:
        sql += " AND video_id = ?"
        args.append(video_id)
    with db.connect() as con:
        plays = con.execute(sql + " ORDER BY at, id", args).fetchall()
    per: dict[str, Row] = {}
    for vid, at, out, position, length in plays:  # oldest first, so the last word on each video wins
        if out == "full" or (position is not None and length and position >= length * FULL):
            per.pop(vid, None)  # finished, here or over several plays
        elif out == "partial":
            per[vid] = dict(video_id=vid, position=position, length=length, at=at)
        elif vid in per:  # a short look after it: still unfinished, and picks up where that left it
            if position is not None:
                per[vid].update(position=position)
            per[vid]["at"] = at
    return sorted(per.values(), key=lambda p: p["at"], reverse=True)


def unfinished(limit: int = CONTINUE_LIMIT, now: str | None = None) -> list[Row]:
    """Continue watching: the library's videos (as library.videos gives them) the watching side shows, each with `resume` (seconds) and
    `progress` (0-1, how far through it that is), most recently played first."""
    found = _unfinished(now)
    if not found:
        return []
    ok, args = library.shown(now)
    ids = [p["video_id"] for p in found]
    with db.connect() as con:
        rows = {
            r["id"]: library.api_row(r)
            for r in db.rows(
                con.execute(
                    f"""SELECT {library.VIDEO_COLUMNS} FROM videos v LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = v.id
                                                             WHERE {ok} AND v.id IN ({", ".join("?" * len(ids))})""",
                    args + ids,
                )
            )
        }
    out: list[Row] = []
    for p in found:
        v = rows.get(p["video_id"])
        if v is None:
            continue
        length = p["length"] or v["duration"]
        progress = min(1.0, max(0.0, (p["position"] or 0) / length)) if length else None
        out.append(dict(v, resume=p["position"], progress=round(progress, 4) if progress is not None else None))
        if len(out) >= limit:
            break
    return out


def last_watched(limit: int = LAST_WATCHED) -> list[str]:
    """The last `limit` different videos played for more than a look (partly or to the end), latest first: what Home's "Similar to last watched" is like."""
    with db.connect() as con:
        found = con.execute(
            "SELECT video_id FROM plays WHERE outcome IN ('partial', 'full') ORDER BY at DESC, id DESC LIMIT ?",
            (limit * 20,),
        ).fetchall()
    return list(dict.fromkeys(r[0] for r in found))[:limit]


def channel_view(channel_id: str, now: str | None = None, source: str | None = None, detail: object = None) -> Row:
    """Record a visit to a channel's page: `{id}`."""
    with db.connect() as con:
        view_id = con.execute(
            "INSERT INTO channel_views (channel_id, at, source, detail) VALUES (?, ?, ?, ?) RETURNING id",
            (channel_id, _now(now), _source(source), _detail(detail)),
        ).scalar_one()
    return dict(id=view_id)


PAGE = 50


def cursor(row: Row) -> str:
    """The cursor that asks for the rows after this one (newest first): `<at>|<id>`."""
    return f"{row['at']}|{row['id']}"


def _after(after: str | None, where: list[str], args: list[Any], t: str) -> None:
    """Adds `rows older than the cursor` to `where`; a cursor that does not parse is ignored (the first page)."""
    at, _, rid = (after or "").rpartition("|")
    if at and rid.isdigit():
        where.append(f"({t}.at < ? OR ({t}.at = ? AND {t}.id < ?))")
        args += [at, at, int(rid)]


def recent(limit: int = PAGE, after: str | None = None, outcome: str | None = None, source: str | None = None) -> Row:
    """One page of plays, newest first: `{items, has_more}`. Each item: `{id, video_id, title, channel_id, channel, thumbnail, at, updated,
    source, detail, detail_title, rank, length, watched, position, outcome}`; the title and channel come from the library, or from the
    cached copy once the video has left it; `detail_title` names what `detail` points at (the channel a channel page was, the group a
    group page was, the video Up next was beside). `outcome` none also finds plays from before outcomes were kept; `source` link also finds those with none. `after` is a cursor."""
    where: list[str] = ["1 = 1"]
    args: list[Any] = []
    if outcome == "none":
        where.append("(p.outcome IS NULL OR p.outcome = ?)")
        args.append("none")
    elif outcome:
        where.append("p.outcome = ?")
        args.append(outcome)
    if source == "link":
        where.append("(p.source IS NULL OR p.source = ?)")
        args.append("link")
    elif source:
        where.append("p.source = ?")
        args.append(source)
    _after(after, where, args, "p")
    with db.connect() as con:
        rows = db.rows(
            con.execute(
                f"""SELECT p.id, p.video_id, COALESCE(v.title, k.title) AS title, v.channel_id, COALESCE(c.title, k.channel) AS channel, v.thumbnail,
                                              p.at, p.updated, COALESCE(p.source, ?) AS source, p.detail, COALESCE(dc.title, dv.title, dg.name) AS detail_title, p.rank,
                                              COALESCE(p.length, v.duration) AS length, p.watched, p.position, COALESCE(p.outcome, ?) AS outcome
                                       FROM plays p LEFT JOIN videos v ON v.id = p.video_id LEFT JOIN channels c ON c.id = v.channel_id LEFT JOIN copies k ON k.video_id = p.video_id
                                       LEFT JOIN channels dc ON p.source = ? AND dc.id = p.detail LEFT JOIN videos dv ON p.source = ? AND dv.id = p.detail
                                       LEFT JOIN video_groups dg ON p.source = ? AND CAST(dg.id AS TEXT) = p.detail
                                       WHERE {" AND ".join(where)} ORDER BY p.at DESC, p.id DESC LIMIT ?""",
                ["link", "none", "channel", "up_next", "group", *args, limit + 1],
            )
        )
    return dict(items=rows[:limit], has_more=len(rows) > limit)


def channel_visits(limit: int = PAGE, after: str | None = None) -> Row:
    """One page of channel page visits, newest first: `{items, has_more}`, each `{id, channel_id, title, thumbnail, at, source, detail,
    detail_title}` (`detail_title`: the video whose page it was opened from)."""
    where: list[str] = ["1 = 1"]
    args: list[Any] = []
    _after(after, where, args, "w")
    with db.connect() as con:
        rows = db.rows(
            con.execute(
                f"""SELECT w.id, w.channel_id, c.title, c.thumbnail, w.at, COALESCE(w.source, ?) AS source, w.detail, dv.title AS detail_title
                                       FROM channel_views w LEFT JOIN channels c ON c.id = w.channel_id LEFT JOIN videos dv ON w.source = ? AND dv.id = w.detail
                                       WHERE {" AND ".join(where)} ORDER BY w.at DESC, w.id DESC LIMIT ?""",
                ["link", "watch", *args, limit + 1],
            )
        )
    return dict(items=rows[:limit], has_more=len(rows) > limit)


def summary(days: int = 30, now: str | None = None) -> Row:
    """The last `days` of viewing in numbers: `{since, days, plays, seconds, videos, outcomes: {none, short, partial, full}, sources: {source:
    {plays, full}}, channel_views: {source: views}}` (`seconds`: seen in all, `videos`: different videos played); plays from before outcomes
    were kept count under none."""
    since = (datetime.datetime.fromisoformat(_now(now)) - datetime.timedelta(days=days)).isoformat(timespec="seconds")
    with db.connect() as con:
        plays = con.execute(
            "SELECT source, outcome, COUNT(*) FROM plays WHERE at >= ? GROUP BY source, outcome", (since,)
        ).fetchall()  # NULLs folded in below (a bound
        views = con.execute(
            "SELECT source, COUNT(*) FROM channel_views WHERE at >= ? GROUP BY source", (since,)
        ).fetchall()  # default in GROUP BY fails on Postgres)
        seconds, videos = con.execute(
            "SELECT COALESCE(SUM(watched), 0), COUNT(DISTINCT video_id) FROM plays WHERE at >= ?", (since,)
        ).one()
    outcomes: dict[str, int] = dict.fromkeys(OUTCOMES, 0)
    sources: dict[str, dict[str, int]] = {}
    viewed: dict[str, int] = {}
    for source, out, n in plays:
        source, out = source or "link", out or "none"
        outcomes[out] = outcomes.get(out, 0) + n
        s = sources.setdefault(source, dict(plays=0, full=0))
        s["plays"] += n
        if out == "full":
            s["full"] += n
    for source, n in views:
        viewed[source or "link"] = viewed.get(source or "link", 0) + n
    return dict(
        since=since,
        days=days,
        plays=sum(outcomes.values()),
        seconds=round(float(seconds), 1),
        videos=videos,
        outcomes=outcomes,
        sources=dict(sorted(sources.items())),
        channel_views=dict(sorted(viewed.items())),
    )
