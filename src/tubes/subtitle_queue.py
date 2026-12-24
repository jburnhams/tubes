"""Picture subtitles read ahead of being wanted: a background loop in the server that takes each Plex video, the newest added first, and when
its only English subtitles are pictures reads them (subtitle_ocr.py). A video added to the library is looked at within a minute. The ids
already dealt with are kept in `data_dir/subtitles/queue.json`; one that failed is tried again after a restart or `RETRY_SECONDS`."""

import json
import os
import sys
import time

from strata_python.files import write_json_atomic
from strata_python.tasks import Ticker

from tubes import db, fetcher, plex, settings, subtitles

DONE = "queue.json"
IDLE_SECONDS = 60.0
NEXT_SECONDS = 2.0
RETRY_SECONDS = 6 * 3600


def _done_path() -> str:
    return os.path.join(settings.data_dir(), subtitles.FOLDER, DONE)


def done() -> set[str]:
    try:
        with open(_done_path(), encoding="utf8") as f:
            return {str(i) for i in json.load(f)}
    except (OSError, ValueError):
        return set()


def plex_videos() -> list[str]:
    """Every Plex video in the library, the newest added first."""
    with db.connect() as con:
        rows = con.execute(
            "SELECT id FROM videos WHERE platform = 'plex' AND gone IS NULL ORDER BY added DESC, id DESC"
        )
        return [r[0] for r in rows]


class Queue:
    """`start()` once when the server starts."""

    def __init__(self) -> None:
        self.ticker = Ticker(
            IDLE_SECONDS, self.tick, name="tubes-subtitle-queue", on_error=self.failed, immediately=True
        )
        self.failures: dict[str, float] = {}  # video id -> when it failed (time.monotonic)

    def step(self) -> str | None:
        """Deal with one video; its id, or None when there is nothing to do now."""
        if not plex.configured() or fetcher.running():
            return None
        seen = done()
        now = time.monotonic()
        vid = next(
            (v for v in plex_videos() if v not in seen and now - self.failures.get(v, -RETRY_SECONDS) >= RETRY_SECONDS),
            None,
        )
        if vid is None:
            return None
        try:
            if subtitles.needs_reading(vid):
                error = subtitles.warm(vid, again=True)
                if error is not None:
                    self.failures[vid] = now
                    return vid
                if subtitles.status(vid, start=False)["state"] == "fetching":
                    return None  # someone is watching it and it is being read for them
        except plex.PlexError as e:
            print(f"tubes: subtitle queue, {vid}: {plex.redact(str(e))}", file=sys.stderr, flush=True)
            self.failures[vid] = now
            return vid
        os.makedirs(os.path.dirname(_done_path()), exist_ok=True)
        write_json_atomic(_done_path(), sorted(seen | {vid}))
        return vid

    def tick(self) -> float:
        return IDLE_SECONDS if self.step() is None else NEXT_SECONDS

    def failed(self, e: BaseException) -> None:
        print(f"tubes: subtitle queue failed: {e}", file=sys.stderr, flush=True)

    def start(self) -> None:
        self.ticker.start()
