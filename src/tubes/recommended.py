"""Recommended: how appealing each video is to the person who watches here, and the order that makes of any list.

A video's desirability is made of three things, each 0 to 1 and weighted by WEIGHTS (so the sum is 0 to 1 too):

  affinity   how much of the channel was watched, lately: each play counts half the seconds seen (at most PLAY_CAP, so a film does not swamp a
             hundred episodes) and half the proportion of the video seen (a full play is all of it), each fading by half every `half_life_days`
             (the eviction score's own half-life), as a share of the channel watched most. A play with no seconds kept counts its outcome's weight
  unseen     no full play of this video yet
  fresh      how new it is, halving about every FRESH_DAYS

Up next (upnext.py) hands that to the shared recommender as each candidate's desirability; every list the watching side shows (Home, a channel's
page, a tag's, Search) is put in this order by default as "Recommended" (`library.videos`, sort `recommended`), and prefetch (prefetch.py) takes
its videos from the top of it, so the one idea of "what is likely to appeal" runs through all of them. A person who wants a strict order picks
another (newest, oldest, most viewed...).

A Search adds (strata_python.recommend.rank, shared with the other apps) how close each title is to the words typed: the score is MATCH_SHARE of that closeness (all the words as whole words, the words
together as a phrase, and few other words in the title) and the rest the video's desirability, so the top result is a close match that is also
likely to appeal. Every word has to be in the title anyway (library.videos); this only orders what matches.

One channel's videos would otherwise fill the top of any list that mixes channels (Home) as soon as the person watches that channel: so the
k-th video of a channel in the order has SPREAD x k taken off its score, which leaves the order within a channel as it is and lets the others
in between.

The ranking of a whole list (all its videos, so that a page can say where to read on from) is kept until something is watched
(`changed`, from viewing.report) or TTL (six hours: the library sync, the nightly fit) passes, so that the pages of one scroll agree and a scroll does not
score the library again for each page. A ranking out of date that way is still served, for up to STALE seconds, while one thread makes a fresh one (a cold
build takes seconds); `changed` starts that for the lists used lately at once. Older than STALE it is built in line. At most MAX_KEPT lists are held. Rankings are kept plain: a visit draws from them (library._visit_order). Every video's score is kept in one table (TABLE, `scores_of`), made the same way (on a watch, nightly
by TTL), so a search or a filter only orders the videos it holds, with no scoring of its own."""

import datetime
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import Any, NamedTuple, TypeVar

import numpy as np
from strata_python.recommend import rank

from tubes import db, settings

WEIGHTS = dict(affinity=0.4, unseen=0.2, fresh=0.4)
PLAY_WEIGHT = {"full": 1.0, "partial": 0.5, "short": 0.1}  # a play with no seconds kept
# The tag types that count toward liking a video, each with how far its share is trusted: franchise, topic, activity and occasion say what a
# video is about; genre, cast, director and studio separate a mixed channel (a film channel) but are broad, so they count for less.
TAG_TYPES = dict(franchise=1.0, topic=1.0, activity=1.0, occasion=1.0, genre=0.3, cast=0.4, director=0.4, studio=0.4)
CHANNEL_SHARE = (
    0.3  # a video with no liked tag takes this much of its channel's share; one with a liked tag takes its tags' alone
)
PLAY_CAP = 1800.0  # seconds of one play that count toward a channel's affinity
AFFINITY_DAYS = 180
FRESH_DAYS = 30.0
MATCH_SHARE = 0.5
SPREAD = 0.1
TTL = (
    6 * 3600.0
)  # seconds a list's ranking is kept at most: it is made again when something is watched (`changed`), and this covers the library sync and the nightly fit
TABLE = "score-table"  # the key of the table of every video's score (library.videos)
MAX_TABLES = 4
MAX_KEPT = 64  # lists kept at once, each a full ranking: the oldest go first
STALE = 86400.0  # seconds after that it is still shown while a fresh one is made behind it (a cold build takes seconds); 0 turns this off

LOG = logging.getLogger(__name__)
T = TypeVar("T")
_KEPT: dict[
    Hashable, tuple[float, Any, int, Callable[[], Any]]
] = {}  # when, what (ids; the table of scores), generation then, how to make it again
generation = 0  # (module state) raised by `changed`: a ranking made before it is out of date
_LOCK = threading.Lock()
_BUILDING: set[Hashable] = set()


def now_of(now: str | None = None) -> datetime.datetime:
    return datetime.datetime.fromisoformat(now) if now else datetime.datetime.now(datetime.UTC)


def play_weight(outcome: str | None, watched: float | None, length: float | None) -> float:
    """What one play says of liking its channel, 0 to 1: half the time given (the seconds watched, at most PLAY_CAP) and half the proportion of
    the video seen (a play counted full, stopped at the credits say, is all of it however long). With no seconds kept, the outcome's own weight."""
    if watched is None:
        return PLAY_WEIGHT.get(outcome or "", 0.0)
    time = min(float(watched), PLAY_CAP) / PLAY_CAP
    seen = 1.0 if outcome == "full" else min(float(watched) / length, 1.0) if length and length > 0 else time
    return (time + seen) / 2


def affinity(now: datetime.datetime) -> dict[str, float]:
    """Each channel's share, 0 to 1, of the most watched one: plays in the last AFFINITY_DAYS, weighted by how far each went and how long ago."""
    since = (now - datetime.timedelta(days=AFFINITY_DAYS)).isoformat(timespec="seconds")
    half_life = settings.get_float("half_life_days")
    totals: dict[str, float] = defaultdict(float)
    with db.connect() as con:
        for r in db.rows(
            con.execute(
                "SELECT v.channel_id AS channel, p.at AS at, p.outcome AS outcome, p.watched AS watched, COALESCE(p.length, v.duration) AS length FROM plays p JOIN videos v ON v.id = p.video_id"
                " WHERE p.at >= ? AND v.channel_id IS NOT NULL",
                (since,),
            )
        ):
            weight = play_weight(r["outcome"], r["watched"], r["length"])
            if weight > 0:
                age = max((now - datetime.datetime.fromisoformat(r["at"])).total_seconds(), 0.0) / 86400.0
                totals[r["channel"]] += weight * 0.5 ** (age / half_life)
    top = max(totals.values(), default=0.0)
    return {c: t / top for c, t in totals.items()} if top > 0 else {}


def tag_affinity(now: datetime.datetime) -> dict[tuple[str, str], float]:
    """Each curated tag's share, 0 to 1, of the most watched one, as `affinity` is of channels: the plays in the last AFFINITY_DAYS of videos that
    carry it (only TAG_TYPES)."""
    since = (now - datetime.timedelta(days=AFFINITY_DAYS)).isoformat(timespec="seconds")
    half_life = settings.get_float("half_life_days")
    totals: dict[tuple[str, str], float] = defaultdict(float)
    types = list(TAG_TYPES)
    marks = ", ".join("?" for _ in types)
    sql = (
        "SELECT t.type AS type, t.key AS key, p.at AS at, p.outcome AS outcome, p.watched AS watched, COALESCE(p.length, v.duration) AS length"  # noqa: S608 (only placeholders are built)
        " FROM plays p JOIN videos v ON v.id = p.video_id JOIN item_tags t ON t.owner = 'video' AND t.owner_id = p.video_id"
        f" WHERE p.at >= ? AND t.type IN ({marks})"
    )
    with db.connect() as con:
        for r in db.rows(con.execute(sql, (since, *types))):
            weight = play_weight(r["outcome"], r["watched"], r["length"])
            if weight > 0:
                age = max((now - datetime.datetime.fromisoformat(r["at"])).total_seconds(), 0.0) / 86400.0
                totals[(r["type"], r["key"])] += weight * 0.5 ** (age / half_life)
    top = max(totals.values(), default=0.0)
    return {k: t / top for k, t in totals.items()} if top > 0 else {}


def finished() -> set[str]:
    """The videos played to the end at least once."""
    with db.connect() as con:
        return {
            r["video_id"] for r in db.rows(con.execute("SELECT DISTINCT video_id FROM plays WHERE outcome = 'full'"))
        }


def age_days(published: object, now: datetime.datetime) -> float:
    """Days since `published`; a missing or unreadable date counts as old, not as an error."""
    try:
        then = datetime.datetime.fromisoformat(str(published).replace("Z", "+00:00"))
    except ValueError:
        return FRESH_DAYS * 4
    if then.tzinfo is None:  # a date with no zone is UTC, as iplayer.stamp reads one
        then = then.replace(tzinfo=datetime.UTC)
    return max((now - then).total_seconds() / 86400.0, 0.0)


class Taste:
    """What a person's plays say, read once for a batch of videos: `parts(v)` is the three parts of a video's desirability, `desirability(v)` their
    weighted sum."""

    def __init__(self, now: datetime.datetime) -> None:
        self.now, self.liked, self.done = now, affinity(now), finished()
        from tubes import learned  # here: learned reads this module's play_weight

        self.fitted = learned.active()
        self.all_tags: dict[str, list[tuple[str, str]]] = {}
        self.aff = learned.history_now(now) if self.fitted is not None else None
        learned.ensure(now)
        self.tags = tag_affinity(now)
        self.tagged: dict[str, list[float]] = {}

    def load(self, ids: Iterable[str] | None = None) -> None:
        """Read which of the liked tags each video carries (those of `ids`, up to a few hundred, else of every video), before `parts` is asked."""
        if self.fitted is not None:
            self._load_all_tags(ids)
            return
        keys = sorted({k for _, k in self.tags})
        if not keys:
            return
        want = list(ids) if ids is not None else None
        if want is not None and not want:
            return  # nothing to look for: `IN ()` is not valid SQL
        sql = f"SELECT owner_id, type, key FROM item_tags WHERE owner = 'video' AND key IN ({', '.join('?' for _ in keys)})"  # noqa: S608 (only placeholders)
        args: list[Any] = list(keys)
        if want is not None and len(want) <= 500:
            sql += f" AND owner_id IN ({', '.join('?' for _ in want)})"
            args += want
        with db.connect() as con:
            for r in db.rows(con.execute(sql, args)):
                share = self.tags.get((r["type"], r["key"]))
                if share:
                    self.tagged.setdefault(r["owner_id"], []).append(share * TAG_TYPES[r["type"]])

    def _load_all_tags(self, ids: Iterable[str] | None) -> None:
        """Every counted tag of these videos (of every video when there are many), for the fitted weights."""
        from tubes import learned

        types = list(learned.TAG_TYPES)
        sql = f"SELECT owner_id, type, key FROM item_tags WHERE owner = 'video' AND type IN ({', '.join('?' for _ in types)})"  # noqa: S608 (only placeholders)
        args: list[Any] = list(types)
        want = list(ids) if ids is not None else None
        if want is not None and not want:
            return
        if want is not None and len(want) <= 500:
            sql += f" AND owner_id IN ({', '.join('?' for _ in want)})"
            args += want
        with db.connect() as con:
            for r in db.rows(con.execute(sql, args)):
                self.all_tags.setdefault(r["owner_id"], []).append((r["type"], r["key"]))
                share = self.tags.get((r["type"], r["key"]))
                if share:  # the same tags the hand rule would read, so `parts` shows the affinity behind the score
                    self.tagged.setdefault(r["owner_id"], []).append(share * TAG_TYPES[r["type"]])

    def affinity_of(self, v: Mapping[str, Any]) -> float:
        """What the person's plays say of liking this video: the mean of its two most liked tags' shares (each trusted as its type allows), which is
        what a franchise across channels and a mixed channel's separate kinds need; with no liked tag, CHANNEL_SHARE of its channel's share."""
        shares = sorted(self.tagged.get(v["id"], ()), reverse=True)[:2]
        if shares:
            return sum(shares) / 2
        return CHANNEL_SHARE * self.liked.get(v["channel_id"], 0.0)

    def parts(self, v: Mapping[str, Any]) -> dict[str, float]:
        return dict(
            affinity=self.affinity_of(v),
            unseen=float(v["id"] not in self.done),
            fresh=0.5 ** (age_days(v.get("published"), self.now) / FRESH_DAYS),
        )

    def desirabilities(self, rows: list[Mapping[str, Any]]) -> dict[str, float]:
        """`desirability` of each of these videos, made at once (with the fitted weights; the tags must have been loaded)."""
        from tubes import learned

        if self.fitted is None or self.aff is None:
            raise RuntimeError("no fitted weights")
        x = learned.matrix(rows, self.now.timestamp(), self.aff, self.all_tags)
        return dict(zip((r["id"] for r in rows), map(float, self.fitted.score(x)), strict=True))

    def desirability(self, v: Mapping[str, Any]) -> float:
        if self.fitted is not None and self.aff is not None:
            from tubes import learned

            x = learned.features(v, self.now.timestamp(), self.aff, self.all_tags.get(v["id"], ()))
            return float(self.fitted.score(np.array([x]))[0])
        parts = self.parts(v)
        return sum(WEIGHTS[k] * parts[k] for k in WEIGHTS)


class Ranked(NamedTuple):
    """A ranking kept plain: `ids` best first, and the score and channel of the top HEAD of them (a search's title match counted in), for a visit's draw."""

    ids: list[str]
    scores: dict[str, float]
    groups: dict[str, str | None]


HEAD = (
    2000  # videos of a ranking whose score a visit's draw can need (the pool, and the ones Home leaves out among them)
)


def order(
    rows: Iterable[Mapping[str, Any]],
    q: str | None = None,
    now: str | None = None,
    draw: Callable[[list[str], Mapping[str, float], Mapping[str, str | None]], list[str]] | None = None,
    table: Mapping[str, tuple[float, str | None]] | None = None,
) -> list[str]:
    """The ids of `ranking`, drawn through `draw` if given (handed that order with each video's score and group, returning the order to use: upnext.draw_list)."""
    r = ranking(rows, q, now, table)
    return draw(r.ids, r.scores, r.groups) if draw else r.ids


def ranking(
    rows: Iterable[Mapping[str, Any]],
    q: str | None = None,
    now: str | None = None,
    table: Mapping[str, tuple[float, str | None]] | None = None,
) -> Ranked:
    """These videos (`id`, `channel_id`, `published`, `title`) in Recommended order: best first, a tie to the newer and then by id. A
    search's words count by how close each title is to them (strata_python.recommend.rank), and one channel's k-th video loses SPREAD x k.
    `table`, if given, has each video's score and channel (`scores_of`), so that nothing is scored here: a search, or any other filter, ranks only the
    videos it holds, from what was made ahead, and a video the table lacks counts by `cheap`."""
    when, query = now_of(now), rank.words(q)
    scores: dict[str, float] = {}
    groups: dict[str, str | None] = {}
    published: dict[str, str] = {}
    rows = list(rows)
    if table is None:  # no table of every video's score: these are scored here
        taste = Taste(when)
        taste.load([v["id"] for v in rows] if len(rows) <= 500 else None)
        worth = taste.desirabilities(rows) if taste.fitted is not None else None

        def score(v: Mapping[str, Any]) -> float:
            return worth[v["id"]] if worth is not None else taste.desirability(v)

    else:

        def score(
            v: Mapping[str, Any],
        ) -> float:  # a video newer than the table counts by its freshness until the table is made again
            return table[v["id"]][0] if v["id"] in table else cheap(v, when)

    for v in rows:
        s = score(v)
        scores[v["id"]] = rank.with_match(rank.match(query, v.get("title")), s, MATCH_SHARE) if query else s
        groups[v["id"]] = v.get("channel_id")
        published[v["id"]] = str(v.get("published") or "")
    ordered = rank.order(rank.spread(scores, groups, SPREAD, published), published)
    head = ordered[:HEAD]
    return Ranked(ordered, {v: scores[v] for v in head}, {v: groups[v] for v in head})


def cheap(v: Mapping[str, Any], now: datetime.datetime) -> float:
    """The score of a video the table of scores does not have yet: unseen and as fresh as it is, with no liking to go on."""
    return WEIGHTS["unseen"] + WEIGHTS["fresh"] * 0.5 ** (age_days(v.get("published"), now) / FRESH_DAYS)


def scores_of(rows: Iterable[Mapping[str, Any]], now: str | None = None) -> dict[str, tuple[float, str | None]]:
    """The table of scores: `{id: (score, channel)}` of these videos (the whole library, for `kept` under TABLE), made with the fitted weights if there
    are any, else the hand rule. A search's title match is not in it: that is blended per query (`order`)."""
    rows = list(rows)
    taste = Taste(now_of(now))
    taste.load(None)
    worth = taste.desirabilities(rows) if taste.fitted is not None else {v["id"]: taste.desirability(v) for v in rows}
    return {v["id"]: (worth[v["id"]], v.get("channel_id")) for v in rows}


def started() -> set[str]:
    """The videos played at all (some of it seen), which Home leaves out of what it draws."""
    with db.connect() as con:
        return {
            r["video_id"]
            for r in db.rows(
                con.execute("SELECT DISTINCT video_id FROM plays WHERE outcome IN ('short', 'partial', 'full')")
            )
        }


def kept[T](key: Hashable, build: Callable[[], T], clock: Callable[[], float] = time.monotonic) -> T:
    """The ranking `build` makes for this list, kept until `changed` or TTL, and served for up to STALE more while a fresh one is built behind it (the list is named by `key`: what it is of, not when it was asked)."""
    now = clock()
    key = (db.engine().url.render_as_string(hide_password=True), key)
    refresh = False
    with _LOCK:
        found = _KEPT.get(key)
        if found and now - found[0] < TTL and found[2] == generation:
            return found[1]
        if found and now - found[0] < STALE:
            refresh = key not in _BUILDING
            if refresh:
                _BUILDING.add(key)  # the old ranking is shown now; one build runs behind it
    if found and now - found[0] < STALE:
        if refresh:  # outside the lock: a runner that works in line takes it again
            REFRESH(lambda: _build(key, build, clock, own=True))
        return found[1]
    return _build(key, build, clock, own=False)


def _is_table(key: Hashable) -> bool:
    return isinstance(key, tuple) and isinstance(key[1], tuple) and key[1][:1] == (TABLE,)  # type: ignore[index]


def _build[T](key: Hashable, build: Callable[[], T], clock: Callable[[], float], own: bool) -> T:
    """Make the ranking and keep it; `own` is the background build, which alone clears its marker in _BUILDING."""
    try:
        gen = generation  # read before the build: a play that lands during it leaves this ranking out of date
        ids = build()
        now = clock()
        with _LOCK:
            for k in [k for k, v in _KEPT.items() if now - v[0] >= max(TTL, STALE)]:
                del _KEPT[k]
            tables = sorted((k for k in _KEPT if _is_table(k)), key=lambda k: _KEPT[k][0])
            for k in tables[: max(0, len(tables) - MAX_TABLES + 1)]:
                del _KEPT[k]  # a few tables at most (one a filter setting): they are whole libraries
            lists: list[Hashable] = [k for k in _KEPT if not _is_table(k)]  # the table is never one of the 'too many'
            for k in sorted(lists, key=lambda k: _KEPT[k][0])[: max(0, len(lists) - MAX_KEPT + 1)]:
                del _KEPT[k]  # the oldest go first when there are too many lists
            if key not in _KEPT or _KEPT[key][0] <= now:  # pragma: no branch (an older build landing late)
                _KEPT[key] = (now, ids, gen, build)
        return ids
    finally:
        if own:
            with _LOCK:
                _BUILDING.discard(key)


def changed(clock: Callable[[], float] = time.monotonic) -> None:
    """Something was watched (a video newly counts): every kept ranking is out of date. The ones in use lately (within TTL) are made again behind the next
    visit, one after another in a thread started at once, so that Home is ready when it is opened; the rest wait for a visit."""
    global generation
    now = clock()
    with _LOCK:
        generation += 1
        todo = [(k, v[3]) for k, v in _KEPT.items() if now - v[0] < TTL and k not in _BUILDING]
        _BUILDING.update(k for k, _ in todo)

    def work() -> None:
        for k, build in todo:
            try:
                _build(k, build, clock, own=True)
            except Exception:  # one list failing does not stop the others (its marker is cleared by _build)
                LOG.exception("A list's ranking could not be made again")

    if todo:
        REFRESH(work)


def _thread(work: Callable[[], None]) -> None:  # pragma: no cover (a thread; tests call it in line)
    def run() -> None:
        try:
            work()
        except Exception:
            LOG.exception("A list's ranking could not be refreshed")

    threading.Thread(target=run, daemon=True, name="tubes-list-refresh").start()


REFRESH: Callable[[Callable[[], Any]], None] = _thread  # replaced in tests


_VISITS: dict[Hashable, tuple[float, list[str]]] = {}


def visit(key: Hashable, ids: list[str] | None = None, clock: Callable[[], float] = time.monotonic) -> list[str] | None:
    """The order a list was last shown in (drawn, for Home), for the pages that follow its first one: given `ids` it is kept, else it is read (None past TTL
    or with none kept). A few at once."""
    now = clock()
    key = (db.engine().url.render_as_string(hide_password=True), key)
    with _LOCK:
        if ids is not None:
            for k in [k for k, (at, _) in _VISITS.items() if now - at >= TTL]:
                del _VISITS[k]
            while len(_VISITS) >= MAX_KEPT:
                del _VISITS[min(_VISITS, key=lambda k: _VISITS[k][0])]
            _VISITS[key] = (now, ids)
            return ids
        found = _VISITS.get(key)
        return found[1] if found and now - found[0] < TTL else None


def reset() -> None:
    """Forget every kept ranking (tests; a change that must show at once)."""
    with _LOCK:
        _KEPT.clear()
        _BUILDING.clear()
        _VISITS.clear()
