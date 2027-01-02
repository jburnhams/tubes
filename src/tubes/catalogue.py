"""The library, write side: adding channels and videos from YouTube, syncing channels' uploads, removing and restarting them. Ported from the
storage service (src/services/youtube.ts and its routes), which managed the library before Tubes did; library.py reads what this writes.

A channel added here is followed: a sync reads its uploads playlist (youtube.uploads_page) a page of 50 at a time and asks for the details
of the videos not already held, 50 per call. The first sync of a channel walks every page back to its first upload; the page token is saved
after each page, so a sync that stops part way (an error, a restart, the quota) resumes from there next time. Once every page has been read
(`complete`), a sync reads only the newest pages until one brings nothing new, so keeping 20 channels current costs a few calls each. This
differs from storage, which re-read the whole playlist on every sync; the result is the same, at a fraction of the quota.

A video added on its own whose channel is not in the library brings its channel in unfollowed (`follow` false): the channel is named on the
watching side, but a sync leaves it alone. Adding the channel itself follows it.

Videos YouTube no longer has (deleted, made private, their account closed) are hidden, never deleted: `recheck` asks YouTube about a rolling
slice of the library after each sync of every followed channel (RECHECK videos, one unit per 50, oldest checked first, so the whole library
comes round every few days) and marks the missing ones `gone`; playing one whose fetch yt-dlp says is unavailable marks it at once
(`mark_gone`, from fetcher.py). A later recheck that finds it again, or a fetch that succeeds, clears the mark, so a video that was private
for a while comes back, and a wrong guess from yt-dlp's wording costs no more than a few days hidden. The watching side reports videos it
finds missing (a thumbnail that fails or is YouTube's placeholder, a fetch that fails) through POST /api/videos/check: `report` rechecks
those at once, so a report is never taken on trust, and skips any asked about in the last REPORT_GAP.

A stream that is live now or scheduled (`live`, see youtube.live) is hidden until it ends: a running one cannot be fetched whole and a
scheduled one cannot be played at all, so every recheck after a sync asks about each of them (they are few) before its rolling slice. A
past stream or premiere (`was`) is shown, but a past stream's recording is often cut or taken down soon after, so a past one a page is about
to show is asked about again if it was not in the last LIVE_GAP (`recheck_past`, from the server's video reads), and at once if its
thumbnail fails (`report`); one YouTube no longer has is hidden as `gone` like any other. The mark comes with the video's details, so the
sync sets it as a video is added and the recheck on videos added before it existed (`tubes recheck --all` does the whole library at once,
a unit per 50 videos).

iPlayer programmes and episodes (iplayer.py) are kept the same way, as channels and videos with `platform` 'iplayer'. iPlayer has no quota,
so a sync of a programme reads every page of its episodes (200 a page) and refreshes them all, catching new ones, changed titles and new
expiry dates in one pass; an episode no longer listed is marked `gone`. One whose `expires` has passed is hidden by library.py on its own,
without a sync, unless it is cached: a copy already fetched stays watchable until the cache evicts it. The YouTube recheck and the watching
side's reports leave iPlayer episodes alone.

`Job` runs a sync of several channels in a background thread for the web server, one at a time, and reports how far it has got; the timer
runs `tubes sync` (cli.py), which calls `sync` directly."""

import datetime
import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, cast

from tubes import cache, db, episodes, iplayer, library, metadata, oak, plex, quota, youtube
from tubes.db import Row
from tubes.shape import Json, obj

Progress = Callable[[int], None]  # called with how many videos a sync has added so far

RECHECK = 2500  # videos per recheck: 50 quota units of the 10,000 a day
LIVE_GAP = datetime.timedelta(days=1)  # a past stream is asked about again after this (see the notes)
REPORT_GAP = datetime.timedelta(
    minutes=10
)  # a reported video asked about this recently is not asked again (a page of broken thumbnails, reloaded)
CHANNEL_FIELDS = (
    "platform",
    "title",
    "handle",
    "thumbnail",
    "description",
    "published",
    "country",
    "language",
    "subscribers",
    "total_videos",
    "views",
    "uploads",
    "kind",
    "tagline",
    "network",
    "content_rating",
    "min_age",
    "kids",
    "colours",
    "source",
)
VIDEO_FIELDS = (
    "platform",
    "channel_id",
    "title",
    "published",
    "duration",
    "thumbnail",
    "views",
    "description",
    "likes",
    "comments",
    "definition",
    "live",
    "expires",
    "series",
    "episode",
    "language",
    "captions",
    "regions_allowed",
    "regions_blocked",
    "kind",
    "tagline",
    "year",
    "network",
    "season",
    "content_rating",
    "min_age",
    "kids",
    "width",
    "height",
    "hdr",
    "colours",
    "source",
)
# the shared metadata's fields (metadata.py): a source that does not say one leaves it None
ERRORS = (youtube.YoutubeError, iplayer.IplayerError, plex.PlexError, oak.OakError)
RETRY_DELAY = 30  # seconds before the channels that failed are tried once more (a 503 from YouTube passes); TUBES_SYNC_RETRY overrides (the tests set 0)                          # what a sync notes against a channel and goes on from


class NotFound(LookupError):
    """YouTube or iPlayer, or the library, has no such channel or video; the message says which."""


def _upsert(
    con: db.Connection, table: str, fields: Sequence[str], rows: Iterable[Mapping[str, Any]], keep: Sequence[str] = ()
) -> None:
    """Insert rows, or update every field of the ones already there; a `keep` field (such as when it was added) is only filled if empty."""
    cols = ("id", *fields, *keep)
    rows = [
        {c: r.get(c) for c in cols} for r in rows
    ]  # a field the source does not give is None (and its `meta` is not a column)
    sets = [f"{f} = excluded.{f}" for f in fields] + [f"{k} = COALESCE({table}.{k}, excluded.{k})" for k in keep]
    con.executemany(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)}) ON CONFLICT (id) DO UPDATE SET {', '.join(sets)}",
        rows,
    )


def save_channel(con: db.Connection, row: Row, follow: bool | None = None) -> None:
    _upsert(con, "channels", CHANNEL_FIELDS, [row], keep=("added",))
    metadata.save(con, "channel", [row])
    if follow is not None:
        con.execute("UPDATE channels SET follow = ? WHERE id = ?", (follow, row["id"]))


def update_channel(con: db.Connection, row: Row) -> int:
    """Refresh a channel already in the library, and its metadata; returns 0 when it is not there (it was removed meanwhile), and then writes nothing."""
    held = con.execute(
        f"UPDATE channels SET {', '.join(f'{f} = :{f}' for f in CHANNEL_FIELDS)} WHERE id = :id",
        {k: row.get(k) for k in ("id", *CHANNEL_FIELDS)},
    ).rowcount
    if held:
        metadata.save(con, "channel", [row])
    return held


def save_videos(con: db.Connection, rows: list[Row]) -> None:
    _upsert(con, "videos", VIDEO_FIELDS, rows, keep=("added",))
    metadata.save(con, "video", rows)


def _channel(kind: str, value: str) -> Json:
    item = youtube.channel(kind, value)
    if item is None:
        raise NotFound(f"YouTube has no channel {value}.")
    return item


@quota.purpose("add")
def add(text: str, now: str | None = None) -> Row:
    """Add what a person pasted: a channel (followed, and synced by the caller) or one video. Returns `{kind, channel}` or `{kind, video}`;
    adding something already there refreshes it (and follows a channel that was only there for one of its videos)."""
    now = now or cache.stamp()
    if name := oak.parse(text):
        return add_oak(name, now)
    key = plex.parse(text)
    if key:
        return add_plex(key, now=now)
    bbc = iplayer.parse(text)
    if bbc:
        return add_iplayer(*bbc, now=now)
    kind, value = youtube.parse(text)
    if kind == "video":
        items = youtube.videos([value])
        if not items:
            raise NotFound(f"YouTube has no video {value} (or it is private).")
        row = youtube.video_row(items[0], now)
        with db.connect() as con:
            known = con.execute("SELECT 1 FROM channels WHERE id = ?", (row["channel_id"],)).fetchone()
        if not known:
            ch = youtube.channel("channel", row["channel_id"])
            if ch:
                with db.connect() as con:
                    save_channel(con, youtube.channel_row(ch, now), follow=False)
        with db.connect() as con:
            save_videos(con, [row])
        return dict(kind="video", video=library.video(row["id"]))
    row = youtube.channel_row(_channel(kind, value), now)
    with db.connect() as con:
        save_channel(con, row, follow=True)
    return dict(kind="channel", channel=library.channel(row["id"]))


def add_plex(key: str | int, now: str | None = None) -> Row:
    """Add a Plex show (followed: its episodes come with the sync) or film (under the Plex Films channel), by its ratingKey, as `add`.
    An episode given on its own brings its show in, followed."""
    now = now or cache.stamp()
    m = plex.item(key)
    if m is None:
        raise NotFound(f"Plex has no item {key}.")
    if m.get("type") == "episode" and m.get("grandparentRatingKey"):
        return add_plex(m["grandparentRatingKey"], now)
    if m.get("type") == "show":
        row = plex.channel_row(m, now)
        with db.connect() as con:
            save_channel(con, row, follow=True)
        return dict(kind="channel", channel=library.channel(row["id"]))
    if m.get("type") != "movie":
        raise NotFound(f"Plex item {key} is not a film or a show.")
    with db.connect() as con:
        if not con.execute("SELECT 1 FROM channels WHERE id = ?", (plex.FILMS,)).fetchone():
            save_channel(con, plex.films_row(now), follow=True)
    _save_plex(plex.FILMS, [plex.video_row(m, plex.FILMS, now)])
    return dict(kind="video", video=library.video(plex.video_id(key)))


def add_plex_filter(
    section: str | int, params: Mapping[str, Any] | None, title: str | None, now: str | None = None
) -> Row:
    """Follow a Plex library listing with filters as a channel of its own (plex.py's notes); returns `{kind, channel}`. The same filters
    again refresh the one already followed (and rename it)."""
    now = now or cache.stamp()
    sec = next((s for s in plex.sections() if s["key"] == str(section)), None)
    if sec is None:
        raise NotFound(f"Plex has no film or TV library {section}.")
    name = (title or "").strip() or sec["title"]
    src = json.dumps(dict(section=str(int(section)), params=plex.clean(params)), sort_keys=True)
    with db.connect() as con:
        same = con.execute("SELECT id FROM channels WHERE platform = 'plex' AND source = ?", (src,)).fetchone()
        n = [
            int(r[0][len(plex.FILTER) :])
            for r in con.execute("SELECT id FROM channels WHERE id LIKE ?", (plex.FILTER + "%",))
            if r[0][len(plex.FILTER) :].isdigit()
        ]
        cid = same[0] if same else f"{plex.FILTER}{max(n, default=0) + 1}"
        save_channel(con, plex.filter_row(cid, name, section, params, now), follow=True)
    return dict(kind="channel", channel=library.channel(cid))


def _plex_ranks(con: db.Connection, ids: set[str]) -> dict[str, int]:
    """How specific each of these channels is as a home for a Plex video (`plex.home_rank`)."""
    if not ids:
        return {}
    marks = ", ".join("?" * len(ids))
    return {
        r[0]: plex.home_rank(r[1], r[2])
        for r in con.execute(f"SELECT id, kind, source FROM channels WHERE id IN ({marks})", tuple(ids))
    }


def _save_plex(channel_id: str, rows: list[Row], now: str | None = None) -> int | None:
    """Save Plex videos under a channel, holding it as _store does. One already kept under another Plex channel of the same kind (a film
    in two filters) belongs to that one: it is left as it is, and only its own channel's sync changes it or hides it. A more specific
    home wins: a followed show takes its episodes from a filter that matched them first (`plex.home_rank`).
    `gone` and `checked` come from the rows (Plex's deletedAt and updatedAt). Returns how many were new, or None when the channel was
    removed meanwhile."""
    if not rows:
        return 0
    ids = [r["id"] for r in rows]
    with db.connect() as con:
        if not con.execute("UPDATE channels SET id = id WHERE id = ?", (channel_id,)).rowcount:
            return None
        have = {
            r[0]: r[1]
            for r in con.execute(
                f"SELECT id, channel_id FROM videos WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids)
            )
        }
        rank = _plex_ranks(con, {channel_id, *have.values()})
        mine = [
            r
            for r in rows
            if have.get(r["id"], channel_id) == channel_id or rank.get(channel_id, 0) > rank.get(have[r["id"]], 0)
        ]
        if mine:
            save_videos(con, mine)
            con.executemany(
                "UPDATE videos SET gone = :gone, checked = :checked WHERE id = :id",
                [dict(id=r["id"], gone=r.get("gone"), checked=r.get("checked")) for r in mine],
            )
    return sum(1 for i in ids if i not in have)


def _plex_rows(items: list[Json], channel_id: str, now: str) -> tuple[list[Row], dict[str, Any]]:
    """(rows to save, {id: gone} of the rest) for these list items: an item Plex changed since it was last read (its `updatedAt`, kept as
    `checked`) or not yet kept is read in full; one unchanged only has its `gone` brought up to date (Plex's deletedAt)."""
    keys = [plex.video_id(m["ratingKey"]) for m in items]
    with db.connect() as con:
        held = (
            {
                r[0]: (r[1], r[2])
                for r in con.execute(
                    f"SELECT id, checked, channel_id FROM videos WHERE id IN ({', '.join('?' * len(keys))})",
                    tuple(keys),
                )
            }
            if keys
            else {}
        )
        rank = _plex_ranks(con, {channel_id, *(h[1] for h in held.values())})
    rows: list[Row] = []
    same: dict[str, Any] = {}
    for m in items:
        vid = plex.video_id(m["ratingKey"])
        version, home = held.get(vid, (None, channel_id))
        if home != channel_id:
            if rank.get(channel_id, 0) <= rank.get(home, 0):
                continue  # kept by a channel as specific or more: left to its own sync, which reads it
            version = None  # this channel outranks it: read again, even if unchanged, so that it moves
        if version and version == plex.version(m):
            same[vid] = plex.video_row(m, channel_id, now, details=False)["gone"]
            continue
        full = plex.item(m["ratingKey"])
        rows.append(plex.video_row(full or m, channel_id, now, details=full is not None))
    return rows, same


def sync_plex(channel_id: str, now: str | None = None, progress: Progress | None = None) -> Row:
    """Bring a Plex show, the Films channel or a followed filter up to date (plex.py's notes); returns what `sync_channel` does."""
    now = now or cache.stamp()
    with db.connect() as con:
        c = obj(db.row(con.execute("SELECT id, kind, source FROM channels WHERE id = ?", (channel_id,))))
    if c.get("kind") == "filter":
        src = json.loads(c["source"] or "{}")
        sec = next((s for s in plex.sections() if s["key"] == src.get("section")), None)
        if sec is None:
            raise NotFound(f"Plex has no library {src.get('section')} any more.")
        found = plex.everything(sec["key"], src.get("params"))
        items = found if sec["type"] == "movie" else [e for show in found for e in plex.episodes(show["ratingKey"])]
        title = None
    elif c.get("kind") == "category":
        with db.connect() as con:
            keys = [
                plex.rating_key(r[0]) for r in con.execute("SELECT id FROM videos WHERE channel_id = ?", (channel_id,))
            ]
        items = [m for m in (plex.item(k, details=False) for k in keys if k) if m]
        title = None
    else:
        show = plex.item(plex.rating_key(channel_id))
        if show is None:
            raise NotFound(f"Plex has no show {channel_id} any more.")
        with db.connect() as con:
            held = update_channel(con, plex.channel_row(show, now))
        if not held:
            raise _gone(channel_id)
        items, title = plex.episodes(show["ratingKey"]), show.get("title")
    rows, same = _plex_rows(items, channel_id, now)
    added = _save_plex(channel_id, rows, now)
    if added is None:
        raise _gone(channel_id)
    if same:
        with db.connect() as con:
            con.executemany(
                "UPDATE videos SET gone = :gone WHERE id = :id AND channel_id = :c",
                [dict(id=i, gone=g, c=channel_id) for i, g in same.items()],
            )
    if progress:
        progress(added)
    seen = {plex.video_id(m["ratingKey"]) for m in items}
    with db.connect() as con:
        old = [r[0] for r in con.execute("SELECT id FROM videos WHERE channel_id = ? AND gone IS NULL", (channel_id,))]
        missing = [i for i in old if i not in seen]
        if missing:
            con.executemany(
                "UPDATE videos SET gone = :now WHERE id = :id", [dict(id=i, now=now) for i in missing]
            )  # no longer listed (or no longer matching a filter)
        con.execute(
            "UPDATE channels SET sync_token = NULL, complete = ?, synced = ?, total_videos = ? WHERE id = ?",
            (True, now, len(items), channel_id),
        )
        name = con.execute("SELECT title FROM channels WHERE id = ?", (channel_id,)).fetchone()
    return dict(
        channel=channel_id, title=title or (name[0] if name else channel_id), added=added, pages=1, complete=True
    )


def add_oak(name: str, now: str | None = None) -> Row:
    """Follow an Oak programme (a subject in a year) as a channel; its lessons come with its sync (oak.py's notes)."""
    now = now or cache.stamp()
    about = oak.programme(name)
    with db.connect() as con:
        save_channel(con, oak.channel_row(name, about, now), follow=True)
    return dict(kind="channel", channel=library.channel(oak.channel_id(name)))


def sync_oak(channel_id: str, now: str | None = None, progress: Progress | None = None) -> Row:
    """Bring an Oak programme up to date: lessons not kept yet are asked in full, ones no longer published are `gone`, and the
    channel's guide is loaded again."""
    now = now or cache.stamp()
    with db.connect() as con:
        row = obj(db.row(con.execute("SELECT source FROM channels WHERE id = ?", (channel_id,))))
        known = {r[0] for r in con.execute("SELECT id FROM videos WHERE channel_id = ?", (channel_id,))}
        day = (datetime.datetime.fromisoformat(now) - datetime.timedelta(days=1)).isoformat(timespec="seconds")
        taken = con.execute("SELECT COUNT(*) FROM videos WHERE platform = 'oak' AND added > ?", (day,)).fetchone()
    allowed = oak.PER_DAY - int(taken[0] if taken else 0)  # new lessons still to be taken today, over every programme
    name = str(row.get("source") or "")
    about = oak.programme(name)
    titles = [x["title"] for u in about["units"] for x in u["lessons"]]
    guide: list[tuple[Row, Row, str, Row]] = []
    seen: set[str] = set()
    added = 0
    waiting = 0  # lessons left for a later day
    refused: oak.OakError | None = None  # such as the hourly limit: ask no more, keep what is here, then say so
    for unit in about["units"]:
        for item in unit["lessons"]:
            vid = oak.video_id(item["slug"])
            if vid in seen:
                continue
            found = oak.held(vid)
            if found is None and vid not in known and allowed <= added:
                waiting += 1
            if found is None and refused is None and (vid in known or allowed > added):
                try:
                    found = oak.lesson(item["slug"])
                except oak.OakError as e:
                    refused = e
            if found is None or found.get("none"):
                continue  # no video to give, or not asked yet
            seen.add(vid)
            # the guide finds a lesson's video by title, so one two units share says which it is
            title = f"{item['title']} ({unit['title']})" if titles.count(item["title"]) > 1 else item["title"]
            guide.append((unit, item, title, found))
            video = oak.video_row(found, about, unit, item, channel_id, title, now)
            with db.connect() as con:  # one at a time, so a sync the hourly limit stops keeps what it has
                if not con.execute("UPDATE channels SET id = id WHERE id = ?", (channel_id,)).rowcount:
                    raise _gone(channel_id)
                save_videos(con, [video])
                con.execute("UPDATE videos SET gone = NULL WHERE id = ?", (vid,))
            if vid not in known:
                added += 1
                if progress:
                    progress(added)
    if refused:
        if guide:
            episodes.load(oak.guide(channel_id, guide))
        raise refused
    with db.connect() as con:
        con.executemany(
            "UPDATE videos SET gone = :now WHERE id = :id AND gone IS NULL",
            [dict(id=i, now=now) for i in known - seen],
        )
        picture = next(
            (f"api/oak/file/{oak.video_id(i['slug'])}/{oak.PICTURE}" for _, i, _, f in guide if f["picture"]), None
        )
        con.execute(
            "UPDATE channels SET thumbnail = ?, complete = ?, synced = ?, total_videos = ? WHERE id = ?",
            (picture, not waiting, now, len(seen) + waiting, channel_id),
        )
    if guide:
        episodes.load(oak.guide(channel_id, guide))
    return dict(
        channel=channel_id,
        title=f"Oak {about['subject']}, Year {about['year']}",
        added=added,
        pages=1,
        complete=not waiting,
    )


def add_iplayer(kind: str, pid: str, now: str | None = None) -> Row:
    """Add an iPlayer programme or category (followed) or one episode (its programme comes in unfollowed, or for a one-off its category's
    channel or its network), as `add`."""
    now = now or cache.stamp()
    if kind == "category":
        cat = iplayer.category(pid)
        if cat is None:
            raise NotFound(f"iPlayer has no category {pid}.")
        row = iplayer.category_row(cat, now)
        with db.connect() as con:
            save_channel(con, row, follow=True)
        return dict(kind="channel", channel=library.channel(row["id"]))
    prog = iplayer.programme(pid) if kind in ("programme", "pid") else None
    if prog is None and kind == "programme":
        raise NotFound(f"iPlayer has no programme {pid}.")
    if prog is not None:
        row = iplayer.channel_row(prog, now)
        with db.connect() as con:
            save_channel(con, row, follow=True)
        return dict(kind="channel", channel=library.channel(row["id"]))
    ep = iplayer.episode(pid)
    if ep is None:
        raise NotFound(f"iPlayer does not offer {pid} (it may have expired).")
    row = iplayer.video_row(ep, now)
    with db.connect() as con:
        known = con.execute("SELECT 1 FROM channels WHERE id = ?", (row["channel_id"],)).fetchone()
    if not known:
        tleo = iplayer.programme(row["channel_id"]) if row["channel_id"] == ep.get("tleo_id") else None
        cat_id = iplayer.category_id(row["channel_id"])
        cat = iplayer.category(cat_id) if cat_id else None
        ch = (
            iplayer.channel_row(tleo, now)
            if tleo
            else iplayer.category_row(cat, now)
            if cat
            else iplayer.network_row(ep, now)
        )
        row["channel_id"] = ch["id"]  # its programme is not offered: kept under its network, where it can be found
        with db.connect() as con:
            save_channel(con, ch, follow=False)
    with db.connect() as con:
        save_videos(con, [row])
    return dict(kind="video", video=library.video(row["id"]))


@quota.purpose("add")
def add_videos(ids: Iterable[str], now: str | None = None) -> Row:
    """Add these videos (say, the ones of a channel watched before, from history.py) without following anything: each one's channel comes in
    unfollowed if the library does not have it. Returns `{added, already, missing}`: new to the library, held already (refreshed), and those
    YouTube no longer has (private or removed)."""
    ids = list(dict.fromkeys(ids))
    now = now or cache.stamp()
    if not ids:
        return dict(added=0, already=0, missing=0)
    rows = [youtube.video_row(item, now) for item in youtube.videos(ids)]
    with db.connect() as con:
        have = {
            r[0] for r in con.execute(f"SELECT id FROM videos WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids))
        }
        known = {r[0] for r in con.execute("SELECT id FROM channels")}
    new_channels = sorted({r["channel_id"] for r in rows} - known - {""})
    channels = (
        [youtube.channel_row(item, now) for item in youtube.channels(new_channels, youtube.CHANNEL_PARTS)]
        if new_channels
        else []
    )
    with db.connect() as con:
        for c in channels:
            save_channel(con, c, follow=False)
        save_videos(con, rows)
    return dict(
        added=sum(1 for r in rows if r["id"] not in have),
        already=sum(1 for r in rows if r["id"] in have),
        missing=len(ids) - len(rows),
    )


def remove(channel_id: str) -> Row:
    """Remove a channel and its videos (their cached copies stay until evicted); returns how many videos went."""
    with db.connect() as con:
        if not con.execute("SELECT 1 FROM channels WHERE id = ?", (channel_id,)).fetchone():
            raise NotFound(f"There is no channel {channel_id} in the library.")
        con.execute(
            "DELETE FROM channels WHERE id = ?", (channel_id,)
        )  # the channel first: a sync saving videos holds its row (see _store)
        ids = [r[0] for r in con.execute("SELECT id FROM videos WHERE channel_id = ?", (channel_id,))]
        gone = con.execute("DELETE FROM videos WHERE channel_id = ?", (channel_id,)).rowcount
        metadata.delete(con, "channel", [channel_id])
        metadata.delete(con, "video", ids)
    return dict(channel=channel_id, videos=gone)


def restart(channel_id: str) -> Row:
    """Forget a channel's videos and how far its sync got, so the next sync reads it again from the newest upload back (storage's Resync)."""
    with db.connect() as con:
        if not con.execute("SELECT 1 FROM channels WHERE id = ?", (channel_id,)).fetchone():
            raise NotFound(f"There is no channel {channel_id} in the library.")
        con.execute(
            "UPDATE channels SET sync_token = NULL, complete = ?, synced = NULL WHERE id = ?", (False, channel_id)
        )
        gone = con.execute("DELETE FROM videos WHERE channel_id = ?", (channel_id,)).rowcount
    return dict(channel=channel_id, videos=gone)


def _gone(channel_id: str) -> NotFound:
    return NotFound(f"The channel {channel_id} was removed while it synced.")


def _store(channel_id: str, ids: list[str], now: str) -> int:
    """Save the videos among `ids` that the library does not have yet; returns how many were new. The channel's row is touched in the same
    transaction first: on Postgres that holds it, so a removal (which deletes the channel before its videos) either waits for these videos and
    then deletes them, or has already gone and they are not saved. Either way no video outlives its channel."""
    if not ids:
        return 0
    with db.connect() as con:
        have = {
            r[0] for r in con.execute(f"SELECT id FROM videos WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids))
        }
    new = [i for i in ids if i not in have]
    rows = [youtube.video_row(item, now) for item in youtube.videos(new)] if new else []
    if rows:
        with db.connect() as con:
            held = con.execute("UPDATE channels SET id = id WHERE id = ?", (channel_id,)).rowcount
            if held:
                save_videos(con, rows)
        if not held:
            raise _gone(channel_id)
    return len(rows)


@quota.purpose("sync")
def sync_channel(channel_id: str, now: str | None = None, progress: Progress | None = None) -> Row:
    """Bring one channel up to date (see the module's notes); returns `{channel, title, added, pages, complete}`. `progress(added)` is
    called after each page."""
    now = now or cache.stamp()
    with db.connect() as con:
        c = db.row(con.execute("SELECT id, platform, sync_token, complete FROM channels WHERE id = ?", (channel_id,)))
    if c is None:
        raise NotFound(f"There is no channel {channel_id} in the library.")
    if c["platform"] == "iplayer":
        return sync_programme(channel_id, now, progress)
    if c["platform"] == "oak":
        return sync_oak(channel_id, now, progress)
    if c["platform"] == "plex":
        return sync_plex(channel_id, now, progress)
    row = youtube.channel_row(_channel("channel", channel_id), now)  # fresh counts and the uploads playlist, one unit
    with db.connect() as con:  # an update, never an insert: a channel removed meanwhile stays removed
        held = update_channel(con, row)
    if not held:
        raise _gone(channel_id)
    if not row["uploads"]:
        raise NotFound(f"YouTube gives no uploads for channel {channel_id}.")
    token, complete, added, pages = c["sync_token"], bool(c["complete"]), 0, 0

    def mark(**kw: Any) -> None:
        with db.connect() as con:
            con.execute(
                f"UPDATE channels SET {', '.join(f'{k} = :{k}' for k in kw)} WHERE id = :id", dict(kw, id=channel_id)
            )

    page, first = None, not complete and token is None  # the newest pages, until one brings nothing new
    while True:
        ids, after = youtube.uploads_page(row["uploads"], page)
        pages += 1
        new = _store(channel_id, ids, now)
        added += new
        if progress:
            progress(added)
        if after is None:
            token, complete = None, True
            break  # read to the first upload: nothing left to backfill
        if first:
            token = after
            mark(sync_token=token)  # a first sync: this walk is the backfill, saved as it goes
        elif not new:
            break  # caught up; a backfill (if any) resumes from its token
        page = after
    while not complete and token:  # the rest of an unfinished backfill
        ids, token = youtube.uploads_page(row["uploads"], token)
        pages += 1
        added += _store(channel_id, ids, now)
        complete = token is None
        mark(sync_token=token)
        if progress:
            progress(added)
    mark(sync_token=token, complete=complete, synced=now)
    return dict(channel=channel_id, title=row["title"], added=added, pages=pages, complete=complete)


def sync_programme(channel_id: str, now: str | None = None, progress: Progress | None = None) -> Row:
    """Bring one iPlayer programme, or category (its one-offs), up to date (see the module's notes); returns what `sync_channel` does."""
    now = now or cache.stamp()
    cat = iplayer.category_id(channel_id)
    pages: Callable[[int], tuple[list[Json], bool, int]]  # a page's (episodes, more to come, how many it listed)
    if cat:
        found = iplayer.category(cat)
        if found is None:
            raise NotFound(f"iPlayer has no category {cat} any more.")
        row = iplayer.category_row(found, now)
        pages = lambda page: iplayer.category_page(cat, page)  # noqa: E731  (one-offs, more, programmes listed)
    else:
        prog = iplayer.programme(channel_id)
        if prog is None:
            raise NotFound(f"iPlayer has no programme {channel_id} any more.")
        row = iplayer.channel_row(prog, now)
        pages = lambda page: (*(r := iplayer.episodes_page(channel_id, page)), len(r[0]))  # noqa: E731
    with db.connect() as con:
        held = update_channel(con, row)
    if not held:
        raise _gone(channel_id)
    seen: list[str] = []
    added, page, more, whole = 0, 0, True, False
    while more:
        page += 1
        eps, more, listed = pages(page)
        rows = [
            r for r in (iplayer.video_row(e, now) for e in eps) if cat or r["channel_id"] == channel_id
        ]  # a programme's list holds only its own; never move one elsewhere
        for r in rows:
            r["channel_id"] = (
                channel_id  # a category keeps every one-off it lists (a one-off documentary's network would be its own)
            )
        if not listed:
            break  # an empty page: the list may be cut short, so nothing is marked gone
        whole = not more
        if not rows:
            continue  # a page of a category's series only: nothing to keep, but the list goes on
        ids = [r["id"] for r in rows]
        seen += ids
        with db.connect() as con:
            have = {
                r[0]
                for r in con.execute(f"SELECT id FROM videos WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids))
            }
            held = con.execute(
                "UPDATE channels SET id = id WHERE id = ?", (channel_id,)
            ).rowcount  # holds the channel, as _store does
            if held:
                save_videos(con, rows)
                con.executemany(
                    "UPDATE videos SET gone = NULL, checked = :now WHERE id = :id", [dict(now=now, id=i) for i in ids]
                )
        if not held:
            raise _gone(channel_id)
        added += sum(1 for i in ids if i not in have)
        if progress:
            progress(added)
    with db.connect() as con:
        old = [r[0] for r in con.execute("SELECT id FROM videos WHERE channel_id = ? AND gone IS NULL", (channel_id,))]
        missing = sorted(set(old) - set(seen)) if whole else []
        if missing:
            con.executemany(
                "UPDATE videos SET gone = :now, checked = :now WHERE id = :id", [dict(id=i, now=now) for i in missing]
            )
        con.execute(
            "UPDATE channels SET sync_token = NULL, complete = ?, synced = ? WHERE id = ?", (True, now, channel_id)
        )
    return dict(channel=channel_id, title=row["title"], added=added, pages=page, complete=True)


@quota.purpose("recheck")
def recheck(
    limit: int | None = None, now: str | None = None, ids: Iterable[str] | None = None, since: str | None = None
) -> Row:
    """The rolling recheck (also the one a sync runs at its end), counted as `recheck` in the quota; see `_recheck`."""
    return _recheck(limit, now, ids, since)


def _recheck(
    limit: int | None = None, now: str | None = None, ids: Iterable[str] | None = None, since: str | None = None
) -> Row:  # undecorated: report and recheck_past keep their own quota purpose
    """Ask YouTube about the `limit` (default RECHECK; 0 for every one) videos checked longest ago, after every stream not over, or about these `ids` (those the library holds, and not checked since `since`): refresh the ones it has (clearing `gone`), mark the rest `gone`. Returns `{checked, gone, back}`:
    how many were asked about, newly hidden, and found again."""
    now = now or cache.stamp()
    limit = RECHECK if limit is None else limit
    was: dict[str, Any]
    with db.connect() as con:
        if ids is not None:
            ids = list(dict.fromkeys(ids))
            rows: Iterable[Any] = (
                con.execute(
                    f"SELECT id, gone, checked FROM videos WHERE platform = 'youtube' AND id IN ({', '.join('?' * len(ids))})",
                    tuple(ids),
                )
                if ids
                else []
            )
            was = {r[0]: r[1] for r in rows if not (since and r[2] and r[2] >= since)}
        else:
            was = dict(
                tuple(r)
                for r in con.execute(
                    "SELECT id, gone FROM videos WHERE platform = 'youtube' AND live IN ('live', 'upcoming')"
                )
            )  # to find the ones that have ended
            sql = "SELECT id, gone FROM videos WHERE platform = 'youtube' ORDER BY COALESCE(checked, ''), id" + (
                " LIMIT ?" if limit else ""
            )
            was.update((r[0], r[1]) for r in con.execute(sql, (limit,) if limit else ()))
    if not was:
        return dict(checked=0, gone=0, back=0)
    found = {r["id"]: r for r in (youtube.video_row(item, now) for item in youtube.videos(list(was)))}
    fields = [f for f in VIDEO_FIELDS if f != "channel_id"]  # a video stays with the channel it was added under
    with db.connect() as con:  # updates only: a video removed meanwhile stays removed
        if found:
            con.executemany(
                f"UPDATE videos SET {', '.join(f'{f} = :{f}' for f in fields)}, gone = NULL, checked = :checked WHERE id = :id",
                [dict({f: r.get(f) for f in fields}, id=i, checked=now) for i, r in found.items()],
            )
            held = {
                r[0]
                for r in con.execute(f"SELECT id FROM videos WHERE id IN ({', '.join('?' * len(found))})", tuple(found))
            }
            metadata.save(
                con, "video", [r for i, r in found.items() if i in held]
            )  # this is how videos added before the metadata existed get it (`tubes recheck --all` does them all)
        missing = [i for i in was if i not in found]
        if missing:
            con.executemany(
                "UPDATE videos SET gone = COALESCE(gone, :now), checked = :now WHERE id = :id",
                [dict(id=i, now=now) for i in missing],
            )
    return dict(checked=len(was), gone=sum(1 for i in missing if not was[i]), back=sum(1 for i in found if was[i]))


@quota.purpose("reported")
def report(ids: Iterable[str], now: str | None = None, gap: datetime.timedelta = REPORT_GAP) -> Row:
    """The watching side found these videos missing, counted as `reported` in the quota; see `_report`."""
    return _report(ids, now, gap)


def _report(ids: Iterable[str], now: str | None = None, gap: datetime.timedelta = REPORT_GAP) -> Row:
    """The watching side found these videos missing: recheck those not asked about in `gap` (see the module's notes). Returns the
    recheck's counts and `hidden`, the ids among them that are hidden now, so the page can drop them at once."""
    now = now or cache.stamp()
    ids = list(dict.fromkeys(ids))
    since = (datetime.datetime.fromisoformat(now) - gap).isoformat(timespec="seconds")
    r = _recheck(now=now, ids=ids, since=since)
    with db.connect() as con:
        gone: set[str] = (
            {
                row[0]
                for row in con.execute(
                    f"SELECT id FROM videos WHERE gone IS NOT NULL AND id IN ({', '.join('?' * len(ids))})", tuple(ids)
                )
            }
            if ids
            else set()
        )
    return dict(r, hidden=[i for i in ids if i in gone])


@quota.purpose("past")
def recheck_past(videos: Iterable[Row], now: str | None = None) -> set[str]:
    """Of these video rows a page is about to show, ask YouTube again about the past streams not asked about in LIVE_GAP, and return the ids
    it no longer has (now hidden), for the caller to leave out. Without a key, or when YouTube refuses, nothing is asked and the page shows
    them as they are: the next read tries again, and a fetch that fails still hides one."""
    ids = [v["id"] for v in videos if v.get("live") == "was" and not v.get("gone")]
    if not ids or not youtube.configured():
        return set()
    try:
        return set(_report(ids, now, LIVE_GAP)["hidden"])
    except youtube.YoutubeError:
        return set()


def mark_gone(video_id: str, now: str | None = None) -> None:
    """Hide a video that playing found unavailable, until a recheck or a fetch finds it again."""
    with db.connect() as con:
        con.execute("UPDATE videos SET gone = COALESCE(gone, ?) WHERE id = ?", (now or cache.stamp(), video_id))


def mark_blocked(video_id: str, now: str | None = None) -> None:
    """Hide a video whose fetch YouTube refused as not available in this server's country (a block the Data API's regionRestriction does
    not always list, such as a rights holder's claim). A recheck leaves the mark, since YouTube still has the video; only a fetch that
    succeeds clears it."""
    with db.connect() as con:
        con.execute("UPDATE videos SET blocked = COALESCE(blocked, ?) WHERE id = ?", (now or cache.stamp(), video_id))


def mark_found(video_id: str) -> None:
    with db.connect() as con:
        con.execute(
            "UPDATE videos SET gone = NULL, blocked = NULL WHERE id = ? AND (gone IS NOT NULL OR blocked IS NOT NULL)",
            (video_id,),
        )


class FilterError(ValueError):
    """Raised when a filter for what the watching side shows cannot be used; the message says why, for the person who set it."""


def save_filters(changes: Mapping[str, Any]) -> Row:
    """Merge `changes` into which videos the watching side shows (library.filters: `min_seconds`, `max_seconds`, None for no limit;
    `streams`, 'current' or 'all'; `region`, a country code or None; `languages`, language codes, empty for every one; `unknown_language`,
    'show' or 'hide'; `captions`, 'any' or 'only'; `clips` and `promos`, 'show' or 'hide'), after checking every value (nothing is saved if one is wrong); returns the filters now in force."""
    f = library.filters()
    for k, v in changes.items():
        if k not in library.FILTERS:
            raise FilterError(f"There is no filter called {k}.")
        if k in library.CHOICES:
            if v not in library.CHOICES[k]:
                raise FilterError(f"{k} must be one of {', '.join(library.CHOICES[k])}.")
        elif k == "region":
            if v is not None and not (isinstance(v, str) and re.match(r"^[A-Za-z]{2}$", v.strip())):
                raise FilterError("The country must be a two-letter code, such as GB, or empty.")
            v = v.strip().upper() if v else None
        elif k == "languages":
            codes = cast(list[Any], v) if isinstance(v, list) else []
            if not isinstance(v, list) or not all(
                isinstance(x, str) and re.match(r"^[A-Za-z]{2,3}$", x.strip()) for x in codes
            ):
                raise FilterError("Languages must be a list of two- or three-letter codes, such as en.")
            v = sorted({str(x).strip().lower() for x in codes})
        elif v is not None:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise FilterError(
                    "A length must be a number of seconds, 0 or more."
                )  # 1e309 parses as infinity, which JSON cannot carry back
            v = int(v) if float(v).is_integer() else float(v)
        f[k] = v
    if f["min_seconds"] is not None and f["max_seconds"] is not None and f["min_seconds"] > f["max_seconds"]:
        raise FilterError("The shortest length must not be longer than the longest.")
    with db.connect() as con:
        con.execute(
            "INSERT INTO meta (key, value) VALUES ('shown', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(f),),
        )
    return f


def needs_youtube(channel_ids: Iterable[str] | None = None) -> bool:
    """Whether a sync of these channels (default: every followed one) asks YouTube, so needs its key: iPlayer programmes sync without one."""
    with db.connect() as con:
        if channel_ids is None:
            rows = con.execute("SELECT 1 FROM channels WHERE follow = ? AND platform = 'youtube'", (True,)).fetchall()
        else:
            ids = list(channel_ids)
            if not ids:
                return False
            known = {
                r[0]: r[1]
                for r in con.execute(
                    f"SELECT id, platform FROM channels WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids)
                )
            }
            return any(
                known.get(i, "youtube") == "youtube" for i in ids
            )  # one the library does not know fails as YouTube's would
    return bool(rows)


def followed() -> list[tuple[str, str]]:
    with db.connect() as con:
        return [
            tuple(r)
            for r in con.execute("SELECT id, title FROM channels WHERE follow = ? ORDER BY LOWER(title), id", (True,))
        ]


@quota.purpose("sync")
def sync(
    channel_ids: Iterable[str] | None = None,
    now: str | None = None,
    on_channel: Callable[[str, str], None] | None = None,
    progress: Progress | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Row:
    """Sync these channels (default: every followed one) in turn; returns `{channels: [...], errors: [...], recovered: [...], added, synced}`.
    A failure on one channel is noted (with the videos it had added before it failed, which are kept and counted) and the next goes on,
    except running out of quota, which stops the rest. The channels that failed (but not one that is gone, nor a quota stop) are tried once
    more after the rest, RETRY_DELAY seconds later: most failures pass (YouTube answering 503 for a moment, 2026-11-15), so `errors` holds
    only the ones that failed twice and `recovered` the ones the second try brought round. `on_channel(id, title)` is called before each.
    A sync of every followed channel that did not run out of quota ends with a `recheck` (its result is `recheck`, or None).
    After a sync of every followed channel with no channel still failing, the library's `synced` time moves on."""
    now = now or cache.stamp()
    everything = channel_ids is None
    if everything:
        todo = followed()
    else:
        with db.connect() as con:
            titles = dict(tuple(r) for r in con.execute("SELECT id, title FROM channels"))
        todo = [(i, titles.get(i, i)) for i in channel_ids]
    done: list[Row] = []
    errors: list[Row] = []
    recovered: list[Row] = []

    def one(cid: str, title: str) -> Row | None:
        """Sync one channel; returns its error row, or None when it went through (added to `done`)."""
        if on_channel:
            on_channel(cid, title)
        so_far = [0]

        def counted(added: int, so_far: list[int] = so_far) -> None:
            so_far[0] = added
            if progress:
                progress(added)

        try:
            done.append(sync_channel(cid, now, counted))
            return None
        except NotFound as e:
            return dict(channel=cid, title=title, error=str(e), added=so_far[0], again=False)
        except ERRORS as e:
            return dict(channel=cid, title=title, error=str(e), added=so_far[0], again="quota" not in str(e))

    for cid, title in todo:
        e = one(cid, title)
        if e:
            errors.append(e)
        if e and "quota" in e["error"]:
            break
    again = [e for e in errors if e["again"]]
    if again and not any("quota" in e["error"] for e in errors):
        sleep(float(os.environ.get("TUBES_SYNC_RETRY", RETRY_DELAY)))
        for e in again:
            second = one(e["channel"], e["title"])
            errors.remove(e)
            if second:
                errors.append(
                    dict(second, added=e["added"] + second["added"], error=f"{second['error']} (tried twice)")
                )
            else:
                recovered.append(dict(channel=e["channel"], title=e["title"], error=e["error"], added=e["added"]))
            if second and "quota" in second["error"]:
                break
    for e in errors:
        e.pop("again", None)
    if everything and not errors:
        with db.connect() as con:
            con.execute(
                "INSERT INTO meta (key, value) VALUES ('library_synced', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (now,),
            )
    checked = None
    if everything and not any("quota" in e["error"] for e in errors):
        try:
            checked = recheck(now=now)
        except youtube.YoutubeError as e:
            errors.append(
                dict(channel=None, title="The recheck for videos gone from YouTube", error=str(e), added=0)
            )  # named: not one that stopped the sync
    return dict(
        channels=done,
        errors=errors,
        recovered=recovered,
        added=sum(d["added"] for d in done + errors + recovered),
        synced=now,
        recheck=checked,
    )


def failed(result: Row, limit: int = 2) -> bool:
    """Whether a sync went badly enough to say so (`tubes sync` exits non-zero, so the timer's alert fires): `limit` or more channels still
    failing after their second try, or the quota running out. One channel failing twice is noted in the log and left for the next sync."""
    return sum(1 for e in result["errors"] if e["channel"]) >= limit or any(
        "quota" in e["error"] for e in result["errors"]
    )


class Job:
    """One sync at a time in a background thread, for the web server: `start(ids)` (None: every followed channel), `state()` for the page
    that polls it. Starting while one runs is refused (`Busy`); `follow_up(ids)` instead adds channels to the running sync, which reads them
    after the ones it has (a channel added or started again while a sync runs, so following several in a row fetches each)."""

    class Busy(RuntimeError):
        pass

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.queued: list[str] = []
        self.s: Row = dict(
            running=False, total=0, done=0, current=None, added=0, gone=0, errors=[], started=None, finished=None
        )

    def state(self) -> Row:
        with self.lock:
            return dict(self.s, errors=list(self.s["errors"]))

    def start(self, channel_ids: list[str] | None = None) -> Row:
        with self.lock:
            if self.s["running"]:
                raise Job.Busy("A sync is already running; it says how far it has got.")
            total = len(channel_ids) if channel_ids is not None else len(followed())
            self.s = dict(
                running=True,
                total=total,
                done=0,
                current=None,
                added=0,
                gone=0,
                errors=[],
                started=cache.stamp(),
                finished=None,
            )
        self.thread = threading.Thread(target=self._run, args=(channel_ids,), daemon=True, name="tubes-sync")
        self.thread.start()
        return self.state()

    def follow_up(self, channel_ids: Iterable[str]) -> Row:
        """Sync these channels after the running sync's own, or start a sync of them if none runs."""
        with self.lock:
            if self.s["running"]:
                new = [c for c in channel_ids if c not in self.queued]
                self.queued += new
                self.s["total"] += len(new)
                return dict(self.s, errors=list(self.s["errors"]))
        return self.start(list(channel_ids))

    def _run(self, channel_ids: list[str] | None) -> None:
        base = [0]

        def on_channel(cid: str, title: str) -> None:
            with self.lock:
                if self.s["current"]:
                    self.s["done"] += 1
                self.s["current"] = title
                base[0] = self.s["added"]

        def progress(added: int) -> None:
            with self.lock:
                self.s["added"] = base[0] + added

        try:
            while True:
                with self.lock:
                    before = self.s["added"]
                r = sync(channel_ids, on_channel=on_channel, progress=progress)
                with self.lock:
                    self.s.update(
                        errors=self.s["errors"] + r["errors"],
                        added=before + r["added"],
                        gone=self.s["gone"] + obj(r["recheck"]).get("gone", 0),
                    )
                    channel_ids, self.queued = self.queued, []
                if not channel_ids:
                    break
        except Exception as e:  # the database went away, say: the page must still stop waiting
            with self.lock:
                self.s["errors"].append(dict(channel=None, title=None, error=f"The sync stopped: {e}"))
        finally:
            with self.lock:
                self.queued = []
                self.s.update(running=False, current=None, done=self.s["total"], finished=cache.stamp())

    def wait(self, timeout: float | None = None) -> None:
        if self.thread:
            self.thread.join(timeout)
