"""Up next: the videos beside the one playing, picked by the shared recommender (strata_python.recommend) so that the same few do not come up every time.

Until now Up next was a plain random pick of the library (`library.shuffle`). Here a video's score is made of three things, each 0 to 1:

  affinity   how much of the channel's videos were watched, lately: a full play counts 1, a partial play half, a look a tenth, each fading by
             half every `half_life_days` (the eviction score's own half-life), as a share of the channel Up next knows best
  unseen     no full play of this video yet
  fresh      how new it is, halving about every FRESH_DAYS

and the engine's fixed rule turns that into a score of 1 to 2. What stops the same videos coming round is the engine's own balance:

  - a softmax draw (TEMPERATURE), not the best first: a second-best video comes up often, the tenth now and then
  - a tenth of the draws (SLICE) uniform over the channels, then the videos in a channel, so a channel with 3,000 videos does not take the page
  - what was offered in the last SHOWN_DAYS counts as shown, fading by half every day (`fatigue`), however popular it is
  - each pick makes the rest of its channel count as more shown, so a list is not one channel

Every request is one decision in the recommender's log (`recommend_*` tables: the candidates, their scores and the chance of each pick) with an
`offered` event for each video put in the list, and a `played` event when one of them is played soon after (`played`, from `viewing.start`); the first
are what "shown lately" is read from, and both are what later work learns from (the play's row says how it went). They are kept
LOG_DAYS and pruned as new ones come in.

`Settings` `up_next_engine` (default on) turns it off, back to the random pick; so does any failure here, which is logged and never reaches the page."""

import datetime
import logging
import secrets
from collections import defaultdict
from collections.abc import Mapping

from strata_python import recommend
from strata_python.recommend.store import DecisionLog

from tubes import db, library, settings
from tubes.db import Row
from tubes.models import RECOMMEND

LOG = logging.getLogger(__name__)
PRESET = recommend.Preset("upnext@1", temperature=0.15, slice_share=0.1, fatigue=1.0, group_exposure=0.6)
POOL = 150  # videos scored for one list: a random part of the library (all of it for a small one)
WEIGHTS = dict(affinity=0.5, unseen=0.3, fresh=0.2)
PLAY_WEIGHT = {"full": 1.0, "partial": 0.5, "short": 0.1}
AFFINITY_DAYS = 180
FRESH_DAYS = 120.0
SHOWN_DAYS = 7
SHOWN_HALF_LIFE_S = 86400.0
LOG_DAYS = 30
PLAY_WINDOW_HOURS = 12  # a play this soon after an offer counts as what it led to
SURFACE = "up_next"
PERSON = "home"  # one library, one household: the log has no one else to tell apart


def _time(now: str | None) -> datetime.datetime:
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
    with db.connect() as con:
        return {
            r["video_id"] for r in db.rows(con.execute("SELECT DISTINCT video_id FROM plays WHERE outcome = 'full'"))
        }


def shown_lately(log: DecisionLog, now: datetime.datetime) -> dict[str, float]:
    """For each video offered in the last SHOWN_DAYS, how much it counts as shown (recommend.decayed_exposure)."""
    since = (now - datetime.timedelta(days=SHOWN_DAYS)).timestamp()
    times: dict[str, list[float]] = defaultdict(list)
    for e in log.events(since=since):
        if e.name == "offered" and e.activity:
            times[e.activity].append(e.at)
    return {v: recommend.decayed_exposure(ts, now.timestamp(), SHOWN_HALF_LIFE_S) for v, ts in times.items()}


def candidates(count: int, channel_id: str | None, now: str | None) -> list[Row]:
    """Up to POOL videos the lists would show, at random; from one channel when given."""
    return library.shuffle(max(count, POOL), channel_id, now)


def _age_days(published: object, now: datetime.datetime) -> float:
    """Days since `published`; a missing or unreadable date counts as old, not as an error."""
    try:
        then = datetime.datetime.fromisoformat(str(published).replace("Z", "+00:00"))
    except ValueError:
        return FRESH_DAYS * 4
    if then.tzinfo is None:  # a date with no zone is UTC, as iplayer.stamp reads one
        then = then.replace(tzinfo=datetime.UTC)
    return max((now - then).total_seconds() / 86400.0, 0.0)


def activities(rows: list[Row], now: datetime.datetime, log: DecisionLog) -> list[recommend.Activity]:
    liked, done, shown = affinity(now), finished(), shown_lately(log, now)
    out: list[recommend.Activity] = []
    for v in rows:
        age = _age_days(v.get("published"), now)
        parts = dict(
            affinity=liked.get(v["channel_id"], 0.0), unseen=float(v["id"] not in done), fresh=0.5 ** (age / FRESH_DAYS)
        )
        out.append(
            recommend.Activity(
                v["id"],
                desirability=sum(WEIGHTS[k] * parts[k] for k in WEIGHTS),
                group=v["channel_id"],
                exposure=shown.get(v["id"], 0.0),
                features={k: round(x, 4) for k, x in parts.items()},
            )
        )
    return out


def prune(log: DecisionLog, now: datetime.datetime) -> None:
    cutoff = (now - datetime.timedelta(days=LOG_DAYS)).timestamp()
    t = RECOMMEND
    with log.engine.begin() as con:
        from sqlalchemy import delete, select

        old = select(t.decisions.c.id).where(t.decisions.c.at < cutoff)
        con.execute(delete(t.events).where(t.events.c.decision.in_(old)))
        con.execute(delete(t.decisions).where(t.decisions.c.at < cutoff))


def pick(count: int = 24, channel_id: str | None = None, now: str | None = None) -> list[Row]:
    """`count` videos for Up next, in the order the engine drew them; recorded as one decision with an `offered` event each."""
    when = _time(now)
    rows = candidates(count, channel_id, now)
    if not rows:
        return []
    log = DecisionLog(db.engine(), RECOMMEND)
    by_id: Mapping[str, Row] = {v["id"]: v for v in rows}
    d = recommend.decide(
        activities(rows, when, log),
        preset=PRESET,
        id=f"{SURFACE}:{when.isoformat(timespec='seconds')}:{secrets.token_hex(4)}",
        person=PERSON,
        surface=SURFACE,
        at=when.timestamp(),
        mode="sample",
        size=count,
    )
    d = log.record(d)
    for o in d.offered:
        log.observe(d.id, "offered", at=when.timestamp(), activity=o.activity)
    prune(log, when)
    return [by_id[o.activity] for o in d.offered]


def played(play_id: int, video_id: str, now: str | None = None) -> None:
    """A play started: if Up next offered this video in the last PLAY_WINDOW_HOURS, note that on the decision that offered it (`played`, keyed
    by the play, whose own row says where it was started from and how it went), so what was offered and what it led to can be read together.
    Never raises: a play must start whether or not the log took the note."""
    try:
        when = _time(now).timestamp()
        log = DecisionLog(db.engine(), RECOMMEND)
        offered = [
            e
            for e in log.events(since=when - PLAY_WINDOW_HOURS * 3600)
            if e.name == "offered" and e.activity == video_id
        ]
        if offered:
            log.observe(
                max(offered, key=lambda e: e.at).decision, "played", at=when, activity=video_id, key=f"play:{play_id}"
            )
    except Exception:
        LOG.exception("Up next could not note a play")


def suggested(count: int = 24, channel_id: str | None = None, now: str | None = None) -> list[Row]:
    """Up next's videos: `pick`, or the random pick when the engine is off or fails."""
    if settings.get("up_next_engine") != "true":
        return library.shuffle(count, channel_id, now)
    try:
        return pick(count, channel_id, now)
    except Exception:
        LOG.exception("Up next's picking failed; showing a random pick instead")
        return library.shuffle(count, channel_id, now)
