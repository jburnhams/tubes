"""Up next: the videos beside the one playing, and Home's "Similar to last watched" row, picked by the shared recommender (strata_python.recommend)
so that the same few do not come up every time.

What a candidate is worth is a blend (SIMILARITY_SHARE) of two things, each 0 to 1:

  similarity   how near it is, by the embeddings alone (similar.py), to the video playing, or to the last videos watched (Home's row: the mean over
               them); the nearest candidate counts 1 and the farthest read 0
  desirability recommended.py's: how much the person watches the channel, whether this video is unseen, and how new it is

With no embedding for the video playing (it has none yet) Up next is by desirability alone, over the top of the Recommended order, and Home's row
is left out. The engine's fixed rule turns the blend into a score of 1 to 2, and what stops the same videos coming round is the engine's own balance:

  - a softmax draw (TEMPERATURE), not the best first: a second-best video comes up often, the tenth now and then
  - a tenth of the draws (SLICE) uniform over the channels, then the videos in a channel, so a channel with 3,000 videos does not take the page
  - what was offered in the last SHOWN_DAYS counts as shown, fading by half every day (`fatigue`), however popular it is
  - each pick makes the rest of its channel count as more shown, so a list is not one channel

Every request is one decision in the recommender's log (`recommend_*` tables: the candidates, their scores and the chance of each pick) with an
`offered` event for each video put in the list, and a `played` event when one of them is played soon after (`played`, from `viewing.start`); the first
are what "shown lately" is read from, and both are what later work learns from (the play's row says how it went). They are kept
LOG_DAYS and pruned as new ones come in.

`Settings` `up_next_engine` (default on) turns the draw off, back to the best of the blend first; so does any failure here, which is logged and never
reaches the page.

Home's "Similar to last watched" is a static list: made again (`refresh`, in a thread) whenever a video newly counts as watched (viewing.report),
kept in `meta` under STORED_KEY and read as it is (`stored`), so the row is the same until the next watch and prefetch can warm exactly those
videos. Its one decision and `offered` events are logged when it is made."""

import datetime
import json
import logging
import secrets
import threading
from collections import defaultdict
from collections.abc import Callable, Mapping
from contextlib import suppress

from sqlalchemy.exc import IntegrityError
from strata_python import recommend
from strata_python.recommend import rank
from strata_python.recommend.store import DecisionLog

from tubes import db, library, recommended, settings, similar
from tubes.db import Row
from tubes.models import RECOMMEND

LOG = logging.getLogger(__name__)
PRESET = recommend.Preset("upnext@2", temperature=0.15, slice_share=0.1, fatigue=1.0, group_exposure=0.6)
SIMILARITY_SHARE = (
    0.6  # of a candidate's worth: how near it is to what is playing or was watched; the rest is what is recommended
)
POOL = 150  # videos scored for a list with nothing to be similar to: the top of the Recommended order
SHOWN_DAYS = 7
SHOWN_HALF_LIFE_S = 86400.0
LOG_DAYS = 30
PLAY_WINDOW_HOURS = 12  # a play this soon after an offer counts as what it led to
SURFACE = "up_next"
HOME_SURFACE = "home_similar"
STORED_KEY = "similar_last"
HOME_COUNT = 12  # videos in the stored list

PERSON = "home"  # one library, one household: the log has no one else to tell apart


def _time(now: str | None) -> datetime.datetime:
    return recommended.now_of(now)


def snapshot(now: str | None = None) -> str:
    """The version of today's snapshot (recommending-research's design/engine.md D24), written the first time it is asked for each day: for now what is fixed (the preset, the
    blend, the recommended weights), so every decision names the settings it was made under and a day is one unit to compare. Nothing is fitted yet;
    the nightly fit writes its models as `tubes-fit-DATE`; this records which was in use. Never raises: the decision goes without a version."""
    when = _time(now)
    version = f"upnext-{when.date().isoformat()}"
    try:
        from tubes import learned

        fit = learned.active()
        fitted = fit.version if fit else False
        with suppress(IntegrityError):  # a version is written once: a second try, now or from another request, is this
            DecisionLog(db.engine(), RECOMMEND).save_snapshot(
                version,
                dict(
                    preset=PRESET.version, similarity_share=SIMILARITY_SHARE, weights=recommended.WEIGHTS, fitted=fitted
                ),
                at=when.timestamp(),
            )
    except Exception:
        LOG.exception("The day's snapshot could not be written")
        return ""
    return version


def shown_lately(log: DecisionLog, now: datetime.datetime) -> dict[str, float]:
    """For each video offered or listed in the last SHOWN_DAYS, how much it counts as shown (recommend.decayed_exposure)."""
    since = (now - datetime.timedelta(days=SHOWN_DAYS)).timestamp()
    times: dict[str, list[float]] = defaultdict(list)
    for e in log.events(since=since):
        if e.name in ("offered", "listed") and e.activity:
            times[e.activity].append(e.at)
    return {v: recommend.decayed_exposure(ts, now.timestamp(), SHOWN_HALF_LIFE_S) for v, ts in times.items()}


def candidates(seeds: list[str], count: int, now: str | None, fallback: bool) -> tuple[list[Row], dict[str, float]]:
    """The videos to choose among, with each one's similarity (empty when there is none to speak of): those near the seeds that the lists show; or,
    when no seed has a vector and `fallback` is on, the top of the Recommended order."""
    near = similar.neighbours(seeds) if seeds else {}
    if near:
        return library.by_ids(list(near), now, shown_only=True), near
    if not fallback:
        return [], {}
    rows = library.videos(limit=max(count, POOL), sort=library.RECOMMENDED, now=now, draw=False)["videos"]
    return [r for r in rows if r["id"] not in seeds], {}


def activities(
    rows: list[Row], now: datetime.datetime, log: DecisionLog, near: dict[str, float] | None = None
) -> list[recommend.Activity]:
    taste, shown = recommended.Taste(now), shown_lately(log, now)
    taste.load([v["id"] for v in rows])
    worth = rank.blend(near, {v["id"]: taste.desirability(v) for v in rows}, SIMILARITY_SHARE) if near else {}
    out: list[recommend.Activity] = []
    for v in rows:
        parts = taste.parts(v)
        if near:
            parts["similarity"] = near.get(v["id"], 0.0)
        out.append(
            recommend.Activity(
                v["id"],
                desirability=worth[v["id"]] if near else taste.desirability(v),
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


def pick(
    count: int = 24,
    now: str | None = None,
    current: str | None = None,
    seeds: list[str] | None = None,
    home: bool = False,
) -> list[Row]:
    """`count` videos for a list, in the order the engine drew them; recorded as one decision with an `offered` event each. Up next beside the
    video `current`; or, with `home`, the row of videos like the last watched `seeds` (nothing when none of them has a vector)."""
    when = _time(now)
    near_to = [current] if current else list(seeds or [])
    rows, near = candidates(near_to, count, now, fallback=not home)
    if not rows:
        return []
    if current:
        rows = [r for r in rows if r["id"] != current]
    log = DecisionLog(db.engine(), RECOMMEND)
    by_id: Mapping[str, Row] = {v["id"]: v for v in rows}
    surface = HOME_SURFACE if home else SURFACE
    d = recommend.decide(
        activities(rows, when, log, near),
        preset=PRESET,
        id=f"{surface}:{when.isoformat(timespec='seconds')}:{secrets.token_hex(4)}",
        person=PERSON,
        surface=surface,
        at=when.timestamp(),
        mode="sample",
        size=count,
        snapshot=snapshot(now) or None,
    )
    d = log.record(d)
    for o in d.offered:
        log.observe(d.id, "offered", at=when.timestamp(), activity=o.activity)
    prune(log, when)
    return [by_id[o.activity] for o in d.offered]


RANKED_SURFACES = ("home", "channel", "tag", "group", "search")


def list_surface(channel: str | None, group: int | None, tag: object, searching: bool) -> str:
    """Where a list in Recommended order is shown, one of RANKED_SURFACES: a channel's page, a group's, a tag's, Search (any word or filter) or Home."""
    return (
        "channel" if channel else "group" if group is not None else "tag" if tag else "search" if searching else "home"
    )


LIST_PRESET = recommend.Preset("list@1", temperature=0.15, slice_share=0.1, fatigue=1.0, group_exposure=0.6)
LIST_POOL = 150  # the top of a list's order that the draw reorders; the rest follows in its own order
LIST_DRAW = True  # tests that need a fixed order turn this off


def draw_list(surface: str, size: int, now: str | None = None) -> Callable[..., list[str]]:
    """The `draw` for recommended.order on a list shown at `surface`: the top LIST_POOL of its order is drawn through the shared engine (list mode,
    the surface's shown-lately discount, a channel not filling the page), the rest follows. One decision is logged with a `listed` event for each of
    the first `size` videos (what the page shows). Any failure leaves the order as it was."""

    def draw(ordered: list[str], scores: Mapping[str, float], groups: Mapping[str, str | None]) -> list[str]:
        if not LIST_DRAW or settings.get("up_next_engine") != "true" or len(ordered) < 2:
            return ordered
        try:
            when = _time(now)
            log = DecisionLog(db.engine(), RECOMMEND)
            shown = shown_lately(log, when)
            head, rest = ordered[:LIST_POOL], ordered[LIST_POOL:]
            acts = [
                recommend.Activity(
                    v,
                    desirability=min(max(scores.get(v, 0.0), 0.0), 1.0),
                    group=groups.get(v),
                    exposure=shown.get(v, 0.0),
                )
                for v in head
            ]
            d = recommend.decide(
                acts,
                preset=LIST_PRESET,
                id=f"list:{surface}:{when.isoformat(timespec='seconds')}:{secrets.token_hex(4)}",
                person=PERSON,
                surface=f"list:{surface}",
                at=when.timestamp(),
                mode="sample",
                size=len(head),
                snapshot=snapshot(now) or None,
            )
            drawn = [o.activity for o in d.offered]
            if not recommended.BACKGROUND.get():  # a ranking made behind a visit was shown to nobody: nothing to log
                d = log.record(d)
                for i, v in enumerate(drawn[:size]):
                    log.observe(d.id, "listed", at=when.timestamp(), activity=v, value=float(i))
                prune(log, when)
            return drawn + rest
        except Exception:
            LOG.exception("A list could not be drawn; it keeps its order")
            return ordered

    return draw


def played(play_id: int, video_id: str, now: str | None = None) -> None:
    """A play started: if Up next offered, or a list in Recommended order showed, this video in the last PLAY_WINDOW_HOURS, note that on the decision that put it there (`played`, keyed
    by the play, whose own row says where it was started from and how it went), so what was offered and what it led to can be read together.
    Never raises: a play must start whether or not the log took the note."""
    try:
        when = _time(now).timestamp()
        log = DecisionLog(db.engine(), RECOMMEND)
        offered = [
            e
            for e in log.events(since=when - PLAY_WINDOW_HOURS * 3600)
            if e.name in ("offered", "listed") and e.activity == video_id
        ]
        if offered:
            log.observe(
                max(offered, key=lambda e: e.at).decision, "played", at=when, activity=video_id, key=f"play:{play_id}"
            )
    except Exception:
        LOG.exception("Up next could not note a play")


def best(
    count: int, now: str | None = None, current: str | None = None, seeds: list[str] | None = None, home: bool = False
) -> list[Row]:
    """The same candidates as `pick`, the best `count` of the blend first, with no draw and nothing logged."""
    rows, near = candidates([current] if current else list(seeds or []), count, now, fallback=not home)
    rows = [r for r in rows if r["id"] != current]
    log = DecisionLog(db.engine(), RECOMMEND)
    worth = {a.id: a.desirability or 0.0 for a in activities(rows, _time(now), log, near)}
    return sorted(rows, key=lambda r: -worth[r["id"]])[:count]


def suggested(
    count: int = 24,
    now: str | None = None,
    current: str | None = None,
    seeds: list[str] | None = None,
    home: bool = False,
) -> list[Row]:
    """A list's videos: `pick`, or the best of the blend first when the engine is off or fails."""
    if settings.get("up_next_engine") != "true":
        return best(count, now, current, seeds, home)
    try:
        return pick(count, now, current, seeds, home)
    except Exception:
        LOG.exception("Up next's picking failed; showing the best of the blend instead")
        return best(count, now, current, seeds, home)


def _spawn(work: Callable[[], object]) -> None:  # replaced in tests, which run it at once
    threading.Thread(target=work, name="tubes-similar-last", daemon=True).start()


SPAWN: Callable[[Callable[[], object]], None] = _spawn


def refresh(now: str | None = None) -> list[str]:
    """Make Home's "Similar to last watched" again from the last videos watched and keep it: the ids, best of the draw first. Never raises."""
    from tubes import viewing

    try:
        seeds = viewing.last_watched()
        ids = [v["id"] for v in suggested(HOME_COUNT, now, seeds=seeds, home=True)] if seeds else []
        value = json.dumps(dict(seeds=seeds, ids=ids, at=_time(now).isoformat(timespec="seconds")))
        with db.connect() as con:
            con.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (STORED_KEY, value),
            )
        return ids
    except Exception:
        LOG.exception("Similar to last watched could not be made")
        return []


def refresh_later() -> None:
    SPAWN(refresh)


def stored_ids() -> list[str]:
    """The kept list's ids; made now if there is none yet (nothing was watched since this was added, or the library was just set up)."""
    with db.connect() as con:
        row = con.execute("SELECT value FROM meta WHERE key = ?", (STORED_KEY,)).fetchone()
    if row is None:
        return refresh()
    try:
        return [str(i) for i in json.loads(row[0])["ids"]]
    except (ValueError, KeyError, TypeError):
        return refresh()


def stored(count: int = HOME_COUNT, now: str | None = None) -> list[Row]:
    """Home's "Similar to last watched" as it was last made, the videos the lists still show, at most `count`."""
    return library.by_ids(stored_ids(), now, shown_only=True)[:count]
