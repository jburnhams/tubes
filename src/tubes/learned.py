"""Learned weights for what is likely to appeal: many request-time features of a video, and a nightly fit of how much each counts, with the hand-set
rule as its prior and its baseline (recommending-research design/engine.md D10, D13, D24).

Features (`FEATURES`) are what is known when a list is made, never anything learned after the choice:

  chan_4 chan_14 chan_60    the channel's share of the most watched, with plays fading by half in 4, 14 and 60 days (recency at three scales,
                            so a recent shift outweighs old habit and a rising or fading channel can be told apart)
  tag1_* tag2_*             the same for the video's most and second most liked tag (franchise, topic, activity, occasion in full; genre, cast, director,
                            studio for less, TAG_TYPES), the tags being what carries over between channels and separates a mixed channel
  franchise topic activity genre cast   the best liked tag of each type (at 14 days)
  unseen fresh_7 fresh_30 fresh_365     never played to the end; how new, at three scales
  dur short                 length (log), under five minutes
  recent_channel            its channel is one of the last ten plays'
  english, views            language, and log views (a popularity prior)

No feature names a platform: Takeout, which gives most of the evidence, has no Plex or iPlayer, so a platform feature would learn that they are worse.

The fit (`fit`): positives are the first plays of videos (Tubes' plays, with their watched seconds, and the matched Takeout watches, counted as partial), each with
30 negatives drawn from what the lists show (half uniform, half from channels already watched), features read from plays before the event. A ridge logistic
regression, pulled toward `hand()` (the hand-set rule), with recent events counting more (`EVENT_HALF_LIFE`). The last third of events, in time order, is held
out: the fit is only adopted if the positive ranks better among its negatives than under `hand()` and under the weights in use. It is stored as a snapshot in
the recommender's log (`tubes-fit-DATE`, with the weights and the figures), and `active` reads the latest adopted one; without one the hand rule is used.
It runs in a thread the first time a list is made each day (`ensure`), and never raises."""

import datetime
import logging
import math
import random
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy.exc import IntegrityError
from strata_python.recommend.store import DecisionLog

from tubes import db, library, recommended
from tubes.models import RECOMMEND

LOG = logging.getLogger(__name__)

SCALES = (4.0, 14.0, 60.0)  # half-lives in days of the affinity features
TAG_TYPES: dict[str, float] = dict(
    franchise=1.0, topic=1.0, activity=1.0, occasion=1.0, genre=0.3, cast=0.4, director=0.4, studio=0.4
)
TYPE_FEATURES = ("franchise", "topic", "activity", "genre", "cast")
FEATURES = (
    [f"chan_{int(s)}" for s in SCALES]
    + [f"tag1_{int(s)}" for s in SCALES]
    + [f"tag2_{int(s)}" for s in SCALES]
    + list(TYPE_FEATURES)
    + ["unseen", "fresh_7", "fresh_30", "fresh_365", "dur", "short", "recent_channel", "english", "views"]
)
INDEX = {f: i for i, f in enumerate(FEATURES)}
BIAS = -3.0


def hand() -> np.ndarray:
    """The hand-set rule as a weight vector (the last entry the bias): tags lead, the channel a weaker fallback, unseen and freshness (30 days) counting
    for as much as liking (recommended.WEIGHTS), scaled so that it spreads as a probability does."""
    w = np.zeros(len(FEATURES) + 1)
    w[INDEX["tag1_14"]] = w[INDEX["tag2_14"]] = recommended.WEIGHTS["affinity"] * 0.5
    w[INDEX["chan_14"]] = recommended.WEIGHTS["affinity"] * recommended.CHANNEL_SHARE * 0.5
    w[INDEX["unseen"]] = recommended.WEIGHTS["unseen"]
    w[INDEX["fresh_30"]] = recommended.WEIGHTS["fresh"]
    w[:-1] *= 6.0
    w[-1] = BIAS
    return w


EVENT_HALF_LIFE = 120.0  # days: how fast a training event counts less
NEGATIVES = 30
MAX_EVENTS = 1500
LAMBDA = 0.02  # pull toward the prior
HOLD_OUT = 0.3


@dataclass(frozen=True)
class Weights:
    version: str
    w: np.ndarray  # one per FEATURE, then the bias

    def score(self, x: np.ndarray) -> np.ndarray:
        """Probability-like value 0 to 1 for each row of features."""
        return 1.0 / (1.0 + np.exp(-(x @ self.w[:-1] + self.w[-1])))


# --- features ---------------------------------------------------------------------------------------------------------------------------------------


class History:
    """Decayed sums of what was played per channel and per tag, at each of SCALES, brought forward to a moment only when asked (so a fit can walk
    through time) and normalised to the most played of each kind."""

    def __init__(self) -> None:
        self.sums: dict[tuple[Any, ...], list[tuple[float, float]]] = {}
        self.done: set[str] = set()
        self.recent: list[str] = []  # channels of the last ten plays

    def add(
        self, t: float, channel: str, tags: Iterable[tuple[str, str]], weight: float, full: bool, video: str
    ) -> None:
        for key in [("c", channel), *[("t", k) for k in tags if k[0] in TAG_TYPES]]:
            cells = self.sums.setdefault(key, [(0.0, t)] * len(SCALES))
            self.sums[key] = [
                (v * 0.5 ** (max(t - t0, 0.0) / 86400.0 / s) + weight, t)
                for (v, t0), s in zip(cells, SCALES, strict=True)
            ]
        if full:
            self.done.add(video)
        self.recent = [*self.recent, channel][-10:]

    def at(self, t: float) -> "Affinities":
        chan: list[dict[str, float]] = [{} for _ in SCALES]
        tag: list[dict[tuple[str, str], float]] = [{} for _ in SCALES]
        for key, cells in self.sums.items():
            for i, ((v, t0), s) in enumerate(zip(cells, SCALES, strict=True)):
                d = v * 0.5 ** (max(t - t0, 0.0) / 86400.0 / s)
                if d > 1e-6:
                    (chan if key[0] == "c" else tag)[i][key[1]] = d
        tops = [max(c.values(), default=0.0) or 1.0 for c in chan], [max(c.values(), default=0.0) or 1.0 for c in tag]
        return Affinities(
            [{k: v / tops[0][i] for k, v in c.items()} for i, c in enumerate(chan)],
            [{k: v / tops[1][i] for k, v in c.items()} for i, c in enumerate(tag)],
            self.done,
            set(self.recent),
        )


@dataclass(frozen=True)
class Affinities:
    chan: list[dict[str, float]]  # per scale: channel -> share of the most played, 0 to 1
    tag: list[dict[tuple[str, str], float]]
    done: set[str]
    recent: set[str]  # channels of the last ten plays


def age_days(published: object, t: float) -> float:
    try:
        then = datetime.datetime.fromisoformat(str(published).replace("Z", "+00:00"))
    except ValueError:
        return 3650.0
    if then.tzinfo is None:
        then = then.replace(tzinfo=datetime.UTC)
    return max((t - then.timestamp()) / 86400.0, 0.0)


def features(v: Mapping[str, Any], t: float, a: Affinities, tags: Sequence[tuple[str, str]]) -> list[float]:
    """The feature vector of one video at time `t`: `v` has id, channel_id, published, duration, views, language; `tags` its (type, key) tags."""
    x = [0.0] * len(FEATURES)
    for i, s in enumerate(SCALES):
        x[INDEX[f"chan_{int(s)}"]] = a.chan[i].get(v["channel_id"], 0.0)
        shares = sorted((a.tag[i].get(k, 0.0) * TAG_TYPES[k[0]] for k in tags if k[0] in TAG_TYPES), reverse=True)
        x[INDEX[f"tag1_{int(s)}"]] = shares[0] if shares else 0.0
        x[INDEX[f"tag2_{int(s)}"]] = shares[1] if len(shares) > 1 else 0.0
    mid = a.tag[1]
    for k in tags:
        if k[0] in TYPE_FEATURES:
            j = INDEX[k[0]]
            x[j] = max(x[j], mid.get(k, 0.0))
    age = age_days(v.get("published"), t)
    dur = float(v.get("duration") or 0.0)
    x[INDEX["unseen"]] = float(v["id"] not in a.done)
    x[INDEX["fresh_7"]] = 0.5 ** (age / 7.0)
    x[INDEX["fresh_30"]] = 0.5 ** (age / 30.0)
    x[INDEX["fresh_365"]] = 0.5 ** (age / 365.0)
    x[INDEX["dur"]] = math.log1p(dur / 60.0) / 5.0
    x[INDEX["short"]] = float(0 < dur < 300)
    x[INDEX["recent_channel"]] = float(v["channel_id"] in a.recent)
    x[INDEX["english"]] = float((v.get("language") or "en").startswith("en"))
    x[INDEX["views"]] = math.log1p(float(v.get("views") or 0)) / 20.0
    return x


def matrix(
    rows: Sequence[Mapping[str, Any]], t: float, a: Affinities, tags_of: Mapping[str, Sequence[tuple[str, str]]]
) -> np.ndarray:
    """`features` of every row at once (a library of a hundred thousand is scored for each list): the same numbers, made with arrays where it can."""
    n = len(rows)
    x = np.zeros((n, len(FEATURES)))
    if not n:
        return x
    chans = [r["channel_id"] for r in rows]
    for i, s in enumerate(SCALES):
        look = a.chan[i]
        x[:, INDEX[f"chan_{int(s)}"]] = [look.get(c, 0.0) for c in chans]
    for row, r in enumerate(rows):
        tags = tags_of.get(r["id"])
        if not tags:
            continue
        for i, s in enumerate(SCALES):
            look = a.tag[i]
            shares = sorted((look.get(k, 0.0) * TAG_TYPES[k[0]] for k in tags), reverse=True)
            x[row, INDEX[f"tag1_{int(s)}"]] = shares[0]
            x[row, INDEX[f"tag2_{int(s)}"]] = shares[1] if len(shares) > 1 else 0.0
        mid = a.tag[1]
        for k in tags:
            if k[0] in TYPE_FEATURES:
                j = INDEX[k[0]]
                x[row, j] = max(x[row, j], mid.get(k, 0.0))
    try:
        stamps = np.array([str(r.get("published") or "")[:19] for r in rows], dtype="datetime64[s]")
        if np.isnat(stamps).any():  # an empty date is NaT, not an error: the slow way counts it as old
            raise ValueError("unreadable date")
        age = np.maximum((np.datetime64(int(t), "s") - stamps).astype("timedelta64[s]").astype(float) / 86400.0, 0.0)
    except ValueError:  # an unreadable date somewhere: the slow way, which counts it as old
        age = np.array([age_days(r.get("published"), t) for r in rows])
    dur = np.array([float(r.get("duration") or 0.0) for r in rows])
    x[:, INDEX["unseen"]] = [float(r["id"] not in a.done) for r in rows]
    x[:, INDEX["fresh_7"]] = 0.5 ** (age / 7.0)
    x[:, INDEX["fresh_30"]] = 0.5 ** (age / 30.0)
    x[:, INDEX["fresh_365"]] = 0.5 ** (age / 365.0)
    x[:, INDEX["dur"]] = np.log1p(dur / 60.0) / 5.0
    x[:, INDEX["short"]] = ((dur > 0) & (dur < 300)).astype(float)
    x[:, INDEX["recent_channel"]] = [float(c in a.recent) for c in chans]
    x[:, INDEX["english"]] = [float((r.get("language") or "en").startswith("en")) for r in rows]
    x[:, INDEX["views"]] = np.log1p([float(r.get("views") or 0) for r in rows]) / 20.0
    return x


# --- the fit ----------------------------------------------------------------------------------------------------------------------------------------


def _stamp(s: object) -> float:
    return datetime.datetime.fromisoformat(str(s)).timestamp()


def _events(con: Any, now: float) -> list[dict[str, Any]]:
    """Plays in time order: Tubes' own (with their seconds) then the matched Takeout watches (if its tables are here), the first of each video that
    counted."""
    plays: list[dict[str, Any]] = [
        dict(video=r["video_id"], t=_stamp(r["at"]), outcome=r["outcome"], watched=r["watched"], length=r["length"])
        for r in db.rows(
            con.execute(
                "SELECT p.video_id, p.at, p.outcome, p.watched, COALESCE(p.length, v.duration) AS length FROM plays p JOIN videos v ON v.id = p.video_id"
            )
        )
        if r["outcome"] in ("full", "partial", "short")
    ]
    try:  # pragma: no cover (needs the Omarchy history schema; a database without it is every test's case)
        with db.connect() as other:  # its own connection: a missing table must not spoil the one above
            for r in db.rows(
                other.execute("SELECT video_id, at FROM youtube.watches WHERE video_id IN (SELECT id FROM videos)")
            ):
                at = r["at"]
                t = at.timestamp() if hasattr(at, "timestamp") else _stamp(at)
                plays.append(dict(video=r["video_id"], t=t, outcome="partial", watched=None, length=None))
    except Exception:  # not an Omarchy database with the history loaded: Tubes' own plays only
        LOG.info("No Takeout history here; Tubes' own plays only")
    plays = [p for p in plays if p["t"] <= now]
    plays.sort(key=lambda p: p["t"])
    return plays


@dataclass(frozen=True)
class Fit:
    version: str
    weights: np.ndarray
    adopted: bool
    figures: dict[str, Any]


def rank_fraction(x: np.ndarray, y: np.ndarray, groups: np.ndarray, w: np.ndarray) -> float:
    """Mean over events of the share of the event's negatives that score above its positive (0 is best, 0.5 is chance)."""
    z = x @ w[:-1] + w[-1]
    out: list[float] = []
    for g in sorted(set(groups.tolist())):
        m = groups == g
        zz, yy = z[m], y[m]
        if yy.sum() == 1 and len(yy) > 1:
            out.append(float((zz > zz[yy == 1][0]).sum() / (len(yy) - 1)))
    return float(np.mean(out)) if out else 1.0


def ridge(
    x: np.ndarray, y: np.ndarray, weight: np.ndarray, prior: np.ndarray, lam: float = LAMBDA, steps: int = 1500
) -> np.ndarray:
    """Logistic regression, weighted by event, pulled toward `prior` (the last entry the bias, not pulled)."""
    w = prior.copy()
    total = weight.sum() or 1.0
    for _ in range(steps):
        p = 1.0 / (1.0 + np.exp(-(x @ w[:-1] + w[-1])))
        r = (p - y) * weight / total
        w[:-1] -= x.T @ r + lam * (w[:-1] - prior[:-1])
        w[-1] -= r.sum()
    return w


def fit(now: datetime.datetime, active: Weights | None = None, seed: int = 7) -> Fit | None:
    """Fit the weights on what has been played, compare them held out with the hand rule and the weights in use, and say whether to adopt them. None
    when there is too little to fit."""
    rng = random.Random(seed)  # noqa: S311 (a sample, not a secret)
    t_now = now.timestamp()
    with db.connect() as con:
        plays = _events(con, t_now)
        cond, args = library.shown(now.isoformat(timespec="seconds"))
        vids = {
            r["id"]: r
            for r in library._candidates("", [cond], args)  # pyright: ignore[reportPrivateUsage]
        }
        tag_rows = db.rows(con.execute("SELECT owner_id, type, key FROM item_tags WHERE owner = 'video'"))
    tags: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in tag_rows:
        if r["type"] in TAG_TYPES:
            tags[r["owner_id"]].append((r["type"], r["key"]))
    # the library the lists show now, plus every video played (one that has since gone cannot be a negative, but its play still shapes the history)
    with db.connect() as con:
        extra = {
            r["id"]: r
            for r in db.rows(
                con.execute(
                    "SELECT id, channel_id, published, duration, views, language FROM videos WHERE id IN (SELECT video_id FROM plays)"
                )
            )
        }
    for p in plays:
        if p["video"] in extra and p["video"] not in vids:
            vids[p["video"]] = extra[p["video"]]
    by_channel: dict[str, list[str]] = defaultdict(list)
    for vid, v in vids.items():
        by_channel[v["channel_id"]].append(vid)
    all_ids = list(vids)
    if len(all_ids) < 100:
        return None
    history = History()
    first: set[str] = set()
    xs: list[list[float]] = []
    ys: list[int] = []
    gs: list[int] = []
    wts: list[float] = []
    events: list[tuple[int, float]] = []
    keep = max(1, len(plays) // MAX_EVENTS)
    n = 0
    for p in plays:
        v = vids.get(p["video"])
        if v is None:  # pragma: no cover (a Takeout watch of a video no longer shown)
            continue
        counts = p["video"] not in first and p["outcome"] != "short"
        if counts and n % keep == 0:
            a = history.at(p["t"])
            if (
                a.chan[0] or a.tag[0] or a.chan[1]
            ):  # something to be affine to: the first plays have nothing before them
                negatives: set[str] = set()
                while len(negatives) < NEGATIVES // 2:
                    negatives.add(rng.choice(all_ids))
                watched = list(a.chan[1])
                for _ in range(
                    NEGATIVES * 2 if watched else 0
                ):  # a few watched channels have too few videos to fill it: a bounded try
                    if len(negatives) >= NEGATIVES:
                        break
                    negatives.add(rng.choice(by_channel.get(rng.choice(watched), all_ids)))
                negatives.discard(p["video"])
                g = len(events)
                events.append((g, p["t"]))
                for vid, label in [(p["video"], 1), *[(x, 0) for x in negatives]]:
                    c = vids[vid]
                    if age_days(c.get("published"), p["t"]) > 0 or vid == p["video"]:
                        xs.append(features(c, p["t"], a, tags.get(vid, ())))
                        ys.append(label)
                        gs.append(g)
                        wts.append(0.5 ** ((t_now - p["t"]) / 86400.0 / EVENT_HALF_LIFE))
        if counts:
            n += 1
            first.add(p["video"])
        full = p["outcome"] == "full"
        history.add(
            p["t"],
            v["channel_id"],
            tags.get(p["video"], ()),
            recommended.play_weight(p["outcome"], p["watched"], p["length"]),
            full,
            p["video"],
        )
    if len(events) < 60:
        return None
    x, y, g, wt = np.array(xs), np.array(ys), np.array(gs), np.array(wts)
    cut = int(len(events) * (1 - HOLD_OUT))
    train, test = g < cut, g >= cut
    prior = hand()
    w = ridge(x[train], y[train], wt[train], prior)
    figures: dict[str, Any] = dict(
        events=len(events),
        test_events=len(events) - cut,
        hand=rank_fraction(x[test], y[test], g[test], prior),
        fitted=rank_fraction(x[test], y[test], g[test], w),
    )
    if active is not None:
        figures["active"] = rank_fraction(x[test], y[test], g[test], active.w)
    best_other = min(figures["hand"], figures.get("active", 1.0))
    adopted = figures["fitted"] <= best_other
    if adopted:  # refit on everything, so the weights in use have seen the latest plays too
        w = ridge(x, y, wt, prior)
    version = f"tubes-fit-{now.date().isoformat()}"
    return Fit(version, w, adopted, figures)


# --- storage and use ---------------------------------------------------------------------------------------------------------------------------------


def _thread(work: Any) -> None:  # pragma: no cover (tests replace SPAWN)
    threading.Thread(target=work, name="tubes-fit", daemon=True).start()


SPAWN: Any = _thread  # replaced in tests
_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"at": 0.0, "weights": None, "url": None}
CACHE_S = 300.0
_TRIED = "fit_tried"


def save(f: Fit, now: datetime.datetime) -> None:
    log = DecisionLog(db.engine(), RECOMMEND)
    data = dict(
        weights=dict(zip([*FEATURES, "bias"], map(float, f.weights), strict=True)),
        adopted=f.adopted,
        figures=f.figures,
        kind="tubes-fit",
    )
    try:
        log.save_snapshot(f.version, data, at=now.timestamp())
    except IntegrityError:  # a version is written once; a second fit the same day keeps the first
        LOG.info("The fit %s was already stored", f.version)


def active() -> Weights | None:
    """The weights of the latest adopted fit, kept five minutes; None without one (the hand rule applies)."""
    url = db.engine().url.render_as_string(hide_password=True)
    with _LOCK:
        if _CACHE["url"] == url and time.monotonic() - _CACHE["at"] < CACHE_S:
            return _CACHE["weights"]
    found: Weights | None = None
    try:
        from sqlalchemy import select

        s = RECOMMEND.snapshots
        with db.engine().connect() as c:
            for r in c.execute(
                select(s.c.version, s.c.data).where(s.c.version.like("tubes-fit-%")).order_by(s.c.at.desc()).limit(60)
            ):
                import json

                d = json.loads(r.data)
                if d.get("kind") == "tubes-fit" and d.get("adopted"):
                    w = d["weights"]
                    found = Weights(str(r.version), np.array([w[f] for f in FEATURES] + [w["bias"]]))
                    break
    except Exception:
        LOG.exception("The fitted weights could not be read; the hand rule applies")
    with _LOCK:
        _CACHE.update(at=time.monotonic(), weights=found, url=url)
    return found


_HISTORY: dict[str, Any] = {"at": 0.0, "url": None, "value": None}
HISTORY_S = 60.0  # a list asked for within a minute of another reads the same history


def history_now(now: datetime.datetime) -> Affinities:
    """The affinities as of `now`, from every play (Tubes' and the matched Takeout watches), kept a minute."""
    url = db.engine().url.render_as_string(hide_password=True)
    with _LOCK:
        if _HISTORY["url"] == url and time.monotonic() - _HISTORY["at"] < HISTORY_S and _HISTORY["value"] is not None:
            return _HISTORY["value"]
    value = _history(now)
    with _LOCK:
        _HISTORY.update(at=time.monotonic(), url=url, value=value)
    return value


def _history(now: datetime.datetime) -> Affinities:
    with db.connect() as con:
        plays = _events(con, now.timestamp())
        wanted = {p["video"] for p in plays}
        videos = (
            {r["id"]: r for r in db.rows(con.execute("SELECT id, channel_id FROM videos")) if r["id"] in wanted}
            if wanted
            else {}
        )
        tag_rows = (
            db.rows(con.execute("SELECT owner_id, type, key FROM item_tags WHERE owner = 'video'")) if wanted else []
        )
    tags: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in tag_rows:
        if r["owner_id"] in wanted and r["type"] in TAG_TYPES:
            tags[r["owner_id"]].append((r["type"], r["key"]))
    h = History()
    for p in plays:
        v = videos.get(p["video"])
        if v is not None:
            h.add(
                p["t"],
                v["channel_id"],
                tags.get(p["video"], ()),
                recommended.play_weight(p["outcome"], p["watched"], p["length"]),
                p["outcome"] == "full",
                p["video"],
            )
    return h.at(now.timestamp())


def reset() -> None:
    with _LOCK:
        _CACHE.update(at=0.0, weights=None, url=None)
        _HISTORY.update(at=0.0, url=None, value=None)


def run(now: datetime.datetime | None = None) -> Fit | None:
    """Fit and store (never raises: a failure is logged and the weights in use stay)."""
    when = now or datetime.datetime.now(datetime.UTC)
    try:
        f = fit(when, active())
        if f is not None:
            save(f, when)
            reset()
            LOG.info("Fit %s: adopted=%s %s", f.version, f.adopted, f.figures)
        return f
    except Exception:
        LOG.exception("The nightly fit failed; the weights in use stay")
        return None


def ensure(now: datetime.datetime | None = None) -> None:
    """Start the day's fit in a thread the first time it is asked for each day (once, whether it works or not)."""
    when = now or datetime.datetime.now(datetime.UTC)
    today = when.date().isoformat()
    try:
        with db.connect() as con:
            row = con.execute("SELECT value FROM meta WHERE key = ?", (_TRIED,)).fetchone()
            if row is not None and row[0] == today:
                return
            con.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_TRIED, today),
            )
        SPAWN(lambda: run(when))
    except Exception:
        LOG.exception("The day's fit could not be started")
