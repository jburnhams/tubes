"""Fetching the start of the videos the watching side offers, before anyone plays them, so a play starts at once.

A play of a video with no copy waits for yt-dlp's probe and the first segment: about 4 s signed in, longer when YouTube makes the download
wait (fetcher.py). Here, in a background thread of the server, the first `prefetch_seconds` (default 20) of each video is fetched: first the top
`prefetch_up_next` of the Up next list beside the video last played, then those at the top of the Recommended
order (recommended.py: what Home lists first), taken turn about with Home's "Similar to last watched" list (upnext.py), one at a time, best first, and kept as partial copies (cache.py). Nothing else is prefetched:
what a channel's page or a search offers is not asked for, as the Recommended order is the one idea of what is likely to be played. Played,
such a copy starts from its prefix while the whole video is fetched behind it: the download runs at 20-50 times playback speed, so it is
level with the prefix within a few seconds.

How much: a video whose start is a part the player skips or offers to skip (an intro, a hook, a sponsor read: its `skip_<category>` setting
is ask or auto) gets those parts on top, so a skip lands on fetched video too; at most MAX_SECONDS. About 2-3 MB at 1080p for 20 s.

Going easy on YouTube: each prefetch is a probe (two at once when signed in, as for a play) and two short downloads, so they run one at
a time, GAP_SECONDS apart, never while a play's fetch runs, at most `prefetch_per_day` a day; a video whose prefetch failed is not tried
again for RETRY_HOURS, and YouTube asking to slow down ("try again later", "not a bot") pauses prefetching for PAUSE_SECONDS. iPlayer
episodes are prefetched too (their first segment comes 0.5-2.3 s after Play; their intro points come from iPlayer itself, segments.py);
live and scheduled streams are not.

Subtitles (subtitles.py) are fetched ahead too: with each prefetched start, and, once no start is due, for the other videos on those
lists one at a time, Plex ones included (their video needs no prefetch, but taking a text track out of a large file takes about a
minute). Asking YouTube this way counts towards the day's limit like a prefetch."""

import datetime
import itertools
import re
import sys
import time
from collections.abc import Callable, Sequence

from strata_python.tasks import Ticker

from tubes import cache, fetcher, library, segments, settings, subtitles, upnext, ytdlp
from tubes.db import Row
from tubes.shape import arr, obj

TOP = 40  # how many of the Recommended order's first videos are considered
LISTS = 20  # Up next lists remembered, for the one beside what is played
GAP_SECONDS = 5  # between two prefetches
WAITS = dict(
    busy=5, none=300, off=300, paused=60, limit=900
)  # seconds before looking again, by why nothing was prefetched
PAUSE_SECONDS = 3600  # YouTube asked to slow down
RETRY_HOURS = 24
MAX_SECONDS = 300
SLOW_DOWN = re.compile(
    r"try again later|not a bot|rate.?limit|too many requests|\b429\b|page needs to be reloaded", re.I
)


def length(video_id: str) -> float:
    """How many seconds of a video's start to prefetch: `prefetch_seconds`, after the parts at the very start that the player skips or offers to skip."""
    base = settings.get_float("prefetch_seconds")
    try:
        found = segments.for_video(video_id)
    except Exception:
        return base  # SponsorBlock's answer is a bonus, never a reason not to prefetch
    modes = {c["id"]: c["mode"] for c in arr(found.get("categories"))}
    reach = 0.0
    for s in sorted(arr(found.get("segments")), key=lambda s: s["start"]):
        if s["action"] != "skip" or modes.get(s["category"], "off") == "off":
            continue
        if s["start"] > reach + 1:
            break  # not at the start (or right after one that is)
        reach = max(reach, s["end"])
    return min(reach + base, MAX_SECONDS)


class Prefetcher:
    """The background prefetcher: `start()` once when the server starts, `state()` for System."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        # strata-python's Ticker runs `tick` on a daemon thread: the wait after each step is the one `tick` returns (by why nothing was
        # prefetched), an error waits as long as a pause and never ends the loop (the database went away, say), and the wait is the one `tick` returns.
        self.ticker = Ticker(WAITS["paused"], self.tick, name="tubes-prefetch", on_error=self.failed, immediately=True)
        self.tried: dict[str, float] = {}  # video id -> when its prefetch last ran
        self.day: datetime.date | None = None
        self.count, self.paused_until = 0, 0.0
        self.subtitled: dict[str, float] = {}  # video id -> when its subtitles were last asked for
        self.lists: dict[str, list[str]] = {}  # video id -> the Up next list last shown beside it
        self.playing = ""  # the video last played
        self.last: Row | None = None

    def offered(self, video_id: str, ids: Sequence[str]) -> None:
        """The Up next list shown beside `video_id`, in order; kept for the last LISTS pages, as a page gone back to
        shows its list again without asking."""
        self.lists.pop(video_id, None)
        self.lists[video_id] = list(ids)
        while len(self.lists) > LISTS:
            del self.lists[next(iter(self.lists))]
        if video_id == self.playing:
            self.look()

    def play(self, video_id: str) -> None:
        """A play of `video_id` started: its Up next list is what goes first."""
        self.playing = video_id
        self.look()

    def beside(self) -> list[str]:
        """The first `prefetch_up_next` of the list beside what is playing."""
        return self.lists.get(self.playing, [])[: settings.get_int("prefetch_up_next")]

    def look(self) -> None:
        """Look again now if a long wait is on; never cuts the GAP_SECONDS between two prefetches short."""
        due = self.ticker.next_at
        if due is not None and due - time.time() > GAP_SECONDS:
            self.ticker.poke()

    def candidates(self) -> list[str]:
        """Video ids to consider, in order: the top of the Up next list beside what is playing (`beside`); then the top of the Recommended order and
        Home's "Similar to last watched" list, taken turn about so both are ready."""
        beside = self.beside()
        try:
            top = [v["id"] for v in library.videos(limit=TOP, sort=library.RECOMMENDED, draw=False)["videos"]]
            near = [v["id"] for v in upnext.stored()]
        except Exception as e:
            print(f"tubes: prefetch could not read what to warm: {e}", file=sys.stderr, flush=True)
            return beside
        turns = [i for pair in itertools.zip_longest(near, top) for i in pair if i]
        return list(dict.fromkeys([*beside, *turns]))

    def eligible(self, video_id: str, now: float) -> bool:
        if now - self.tried.get(video_id, -1e12) < RETRY_HOURS * 3600:
            return False
        v = library.video(video_id)
        if (
            not v
            or (v["platform"] or "youtube") not in ("youtube", "iplayer")
            or v["live"] in ("live", "upcoming")
            or v["gone"]
        ):
            return False
        return cache.entry(video_id) is None  # a copy of any kind (even failed, until it is played again) is left alone

    def step(self) -> str:
        """Prefetch one video if one is due; returns its id, or why not: off, paused, busy, limit or none."""
        now = self.clock()
        if settings.get_float("prefetch_seconds") <= 0 or settings.get_int("prefetch_per_day") <= 0:
            return "off"
        if now < self.paused_until:
            return "paused"
        if fetcher.running():
            return "busy"  # a play's fetch has the line and YouTube's attention
        today = datetime.date.fromtimestamp(now)
        if today != self.day:
            self.day, self.count = today, 0
        if self.count >= settings.get_int("prefetch_per_day"):
            return "limit"
        vid = next((v for v in self.candidates() if self.eligible(v, now)), None)
        if vid is None:
            return "none"
        self.tried[vid] = now
        self.count += 1
        v = obj(library.video(vid))
        want = length(vid)
        st: Row
        try:
            st = fetcher.start(vid, v.get("title"), v.get("channel"), background=False, until=want)
        except fetcher.FetchError as e:
            st = dict(state="failed", error=str(e), seconds=0)
        error: str | None = st.get("error") if st["state"] == "failed" else None
        if error and SLOW_DOWN.search(error):
            self.paused_until = now + PAUSE_SECONDS
        if (
            error
            and not (ytdlp.says_gone(error) or ytdlp.says_blocked(error))
            and obj(cache.entry(vid)).get("state") == "failed"
        ):
            cache.forget([vid])  # nothing to show for it; tried again after RETRY_HOURS
        if not error:
            self.subtitle(vid, now)
        self.last = dict(
            video_id=vid, wanted=want, seconds=st.get("seconds", 0), state=st["state"], error=error, at=cache.stamp()
        )
        return vid

    def subtitle(self, video_id: str, now: float) -> None:
        self.subtitled[video_id] = now
        error = subtitles.warm(video_id)
        if error and SLOW_DOWN.search(error):
            self.paused_until = now + PAUSE_SECONDS

    def subtitles_step(self, now: float) -> str:
        """The subtitles of the next listed video that lacks them; returns its id, or `none`."""
        for vid in self.candidates():
            if now - self.subtitled.get(vid, -1e12) < RETRY_HOURS * 3600 or not subtitles.wanted(vid):
                continue
            v = library.video(vid)
            if not v or v["live"] in ("live", "upcoming") or v["gone"]:
                continue
            if (v["platform"] or "youtube") == "youtube":
                self.count += 1
            self.subtitle(vid, now)
            return vid
        return "none"

    def tick(self) -> float:
        """One step; the seconds to wait before the next."""
        did = self.step()
        if did == "none":  # no start is due: the subtitles of what is listed
            did = self.subtitles_step(self.clock())
        return WAITS.get(did, GAP_SECONDS)

    def failed(self, e: BaseException) -> None:
        print(f"tubes: prefetch failed: {e}", file=sys.stderr, flush=True)

    def start(self) -> None:
        self.ticker.start()

    def stop(self) -> None:
        self.ticker.stop(30)

    def state(self) -> Row:
        """For the System page: `{enabled, seconds, today, per_day, paused_until, last}`."""
        paused = (
            datetime.datetime.fromtimestamp(self.paused_until, datetime.UTC).isoformat(timespec="seconds")
            if self.paused_until > self.clock()
            else None
        )
        return dict(
            enabled=settings.get_float("prefetch_seconds") > 0 and settings.get_int("prefetch_per_day") > 0,
            seconds=settings.get_float("prefetch_seconds"),
            today=self.count if self.day == datetime.date.fromtimestamp(self.clock()) else 0,
            per_day=settings.get_int("prefetch_per_day"),
            paused_until=paused,
            last=self.last,
        )
