"""Recommended: how appealing each video is to the person who watches here, and the order that makes of any list.

A video's desirability is made of three things, each 0 to 1 and weighted by WEIGHTS (so the sum is 0 to 1 too):

  affinity   how much of the channel's videos were watched, lately: a full play counts 1, a partial play half, a look a tenth, each fading by
             half every `half_life_days` (the eviction score's own half-life), as a share of the channel watched most
  unseen     no full play of this video yet
  fresh      how new it is, halving about every FRESH_DAYS

Up next (upnext.py) hands that to the shared recommender as each candidate's desirability; every list the watching side shows (Home, a channel's
page, a tag's, Search) is put in this order by default as "Recommended" (`library.videos`, sort `recommended`), and prefetch (prefetch.py) takes
its videos from the top of it, so the one idea of "what is likely to appeal" runs through all of them. A person who wants a strict order picks
another (newest, oldest, most viewed...).

A Search adds how close each title is to the words typed: the score is MATCH_SHARE of that closeness (all the words as whole words, the words
together as a phrase, and few other words in the title) and the rest the video's desirability, so the top result is a close match that is also
likely to appeal. Every word has to be in the title anyway (library.videos); this only orders what matches.

One channel's videos would otherwise fill the top of any list that mixes channels (Home) as soon as the person watches that channel: so the
k-th video of a channel in the order has SPREAD x k taken off its score, which leaves the order within a channel as it is and lets the others
in between.

The ranking of a whole list (all its videos, so that a page can say where to read on from) is kept for TTL seconds per list, so that the pages of
one scroll agree, whatever is played meanwhile, and a scroll does not score the library again for each page."""

import datetime
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import Any

from tubes import db, settings
from tubes.db import Row

WEIGHTS = dict(affinity=0.5, unseen=0.3, fresh=0.2)
PLAY_WEIGHT = {"full": 1.0, "partial": 0.5, "short": 0.1}
AFFINITY_DAYS = 180
FRESH_DAYS = 120.0
MATCH_SHARE = 0.5
SPREAD = 0.05
TTL = 120.0  # seconds a list's ranking is kept

_KEPT: dict[Hashable, tuple[float, list[str]]] = {}
_LOCK = threading.Lock()


def now_of(now: str | None = None) -> datetime.datetime:
    return datetime.datetime.fromisoformat(now) if now else datetime.datetime.now(datetime.UTC)


def affinity(now: datetime.datetime) -> dict[str, float]:
    """Each channel's share, 0 to 1, of the most watched one: plays in the last AFFINITY_DAYS, weighted by how far each went and how long ago."""
    since = (now - datetime.timedelta(days=AFFINITY_DAYS)).isoformat(timespec="seconds")
    half_life = settings.get_float("half_life_days")
    totals: dict[str, float] = defaultdict(float)
    with db.connect() as con:
        for r in db.rows(
            con.execute(
                "SELECT v.channel_id AS channel, p.at AS at, p.outcome AS outcome FROM plays p JOIN videos v ON v.id = p.video_id"
                " WHERE p.at >= ? AND v.channel_id IS NOT NULL",
                (since,),
            )
        ):
            weight = PLAY_WEIGHT.get(r["outcome"] or "", 0.0)
            if weight:
                age = max((now - datetime.datetime.fromisoformat(r["at"])).total_seconds(), 0.0) / 86400.0
                totals[r["channel"]] += weight * 0.5 ** (age / half_life)
    top = max(totals.values(), default=0.0)
    return {c: t / top for c, t in totals.items()} if top > 0 else {}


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

    def parts(self, v: Mapping[str, Any]) -> dict[str, float]:
        return dict(
            affinity=self.liked.get(v["channel_id"], 0.0),
            unseen=float(v["id"] not in self.done),
            fresh=0.5 ** (age_days(v.get("published"), self.now) / FRESH_DAYS),
        )

    def desirability(self, v: Mapping[str, Any]) -> float:
        parts = self.parts(v)
        return sum(WEIGHTS[k] * parts[k] for k in WEIGHTS)


def words(q: str | None) -> list[str]:
    return [w.lower() for w in (q or "").split()]


def match(query: list[str], title: str | None) -> float:
    """0 to 1: how close a title is to the words searched for (which it contains): 0.4 for each as a whole word, 0.3 for them together in order,
    0.3 for how much of the title they make."""
    if not query:
        return 0.0
    in_title = re.findall(r"\w+", (title or "").lower())
    whole = sum(w in in_title for w in query) / len(query)
    phrase = float(" ".join(query) in " ".join(in_title))
    share = min(1.0, len(query) / len(in_title)) if in_title else 0.0
    return 0.4 * whole + 0.3 * phrase + 0.3 * share


def order(rows: Iterable[Mapping[str, Any]], q: str | None = None, now: str | None = None) -> list[str]:
    """The ids of these videos (`id`, `channel_id`, `published`, `title`) in Recommended order: best first, a tie to the newer and then by id."""
    taste, query = Taste(now_of(now)), words(q)
    scored: list[tuple[float, str, str, str]] = []  # score, published, id, channel
    for v in rows:
        s = taste.desirability(v)
        if query:
            s = MATCH_SHARE * match(query, v.get("title")) + (1 - MATCH_SHARE) * s
        scored.append((s, str(v.get("published") or ""), v["id"], v.get("channel_id") or ""))
    scored.sort(key=lambda t: t[2])
    scored.sort(key=lambda t: t[1], reverse=True)
    scored.sort(key=lambda t: t[0], reverse=True)
    seen: dict[str, int] = defaultdict(int)
    spread: list[tuple[float, str]] = []
    for s, _, vid, channel in scored:
        spread.append((s - SPREAD * seen[channel], vid))
        seen[channel] += 1
    spread.sort(key=lambda t: t[0], reverse=True)  # stable: equal scores keep the order above
    return [vid for _, vid in spread]


def kept(key: Hashable, build: Callable[[], list[str]], clock: Callable[[], float] = time.monotonic) -> list[str]:
    """The ranking `build` makes for this list, kept for TTL seconds (the list is named by `key`: what it is of, not when it was asked)."""
    now = clock()
    key = (db.engine().url.render_as_string(hide_password=True), key)
    with _LOCK:
        found = _KEPT.get(key)
        if found and now - found[0] < TTL:
            return found[1]
    ids = build()
    with _LOCK:
        for k in [k for k, (at, _) in _KEPT.items() if now - at >= TTL]:
            del _KEPT[k]
        _KEPT[key] = (now, ids)
    return ids


def reset() -> None:
    """Forget every kept ranking (tests; a change that must show at once)."""
    with _LOCK:
        _KEPT.clear()


def blend(similarity: Mapping[str, float], taste: Taste, rows: Iterable[Row], share: float) -> dict[str, float]:
    """A desirability for each video that mixes its similarity (0 to 1 over the list: the best match 1, the weakest 0) with its own desirability,
    `share` of the one and the rest of the other."""
    lo, hi = min(similarity.values(), default=0.0), max(similarity.values(), default=0.0)
    out: dict[str, float] = {}
    for v in rows:
        sim = (similarity.get(v["id"], lo) - lo) / (hi - lo) if hi > lo else 1.0
        out[v["id"]] = share * sim + (1 - share) * taste.desirability(v)
    return out
