"""Fetching a video into the cache while it plays.

YouTube serves 1080p as separate video and audio streams, which yt-dlp normally downloads whole and merges at the end, so nothing can play until
it finishes. Here two yt-dlp processes write the two streams to stdout (`-o -`), each into a pipe that ffmpeg reads as `pipe:<fd>`, and ffmpeg
copies them, without re-encoding, into HLS: an init segment and 4-second fMP4 segments under a playlist that grows (`event`). The player starts
as soon as the first segment is listed and follows the playlist as it grows. Measured on the home server (2026-11-09): the first segment exists
about 2 s after the start, and downloads run at 100-250 Mbit/s, 20-50 times what 1080p playback needs. ffmpeg cannot fetch YouTube's stream URLs
itself (403), which is why yt-dlp does the downloading.

yt-dlp works out a video's stream URLs once (the probe, about 3.5 s) and the two downloads reuse them (`--load-info-json`) instead of each
working them out again: that saves 2-4 s before the first segment, and the chosen formats cannot vanish between two extractions. Measured on
the home server on eight library videos (2026-11-09, docs/progress.md): YouTube refuses the fast `visionos` client for most of them, yt-dlp
falls back to `web_embedded`, and that client makes the download wait 4-10 s "as required by the site" (an ad); skipping the wait gets a 403.
So the first segment arrives about 3-4.5 s after Play without that wait and 8-13 s with it. About one probe in eight comes back without
usable streams (YouTube's SABR-only answer), so a probe whose streams cannot be chosen is tried once more. A download that fails (ffmpeg or a yt-dlp
stops early: seen once as yt-dlp's "Broken pipe" after ffmpeg had quit, 2026-11-12, when playing again worked) is run once more with
the same probe and streams before the copy is marked failed (`attempts`); a stall (two minutes with nothing) and YouTube saying the
video is gone or blocked are not run again. A failed fetch's log is kept as `failed-fetches/<id>.log` under the data folder (the copy's
folder, and the log in it, are deleted), and the reason goes to the server's log, so the next such failure can be explained.

iPlayer episodes (iplayer.py) need no yt-dlp: their HLS playlists carry tokened segment addresses that ffmpeg reads itself, muxed H.264 +
AAC in MPEG-TS, copied into the same fMP4 HLS (`direct_command`; the AAC needs `aac_adtstoasc` to leave TS). iplayer.stream picks 1080p50
when the episode has it, else 720p50. Should the BBC's services stop answering as iplayer.py expects, yt-dlp's own iPlayer support is
asked for its best muxed HLS stream instead (720p at most, as of 2026-11), so a change there costs quality rather than playback.

Plex films and episodes (plex.py) are read by ffmpeg straight from the Plex server (the file's part address, token included, on this
machine only). Plex never transcodes; what has to change is changed here (`plex_command`): the sound always becomes stereo AAC (Chrome
plays neither DTS nor AC-3), mixed for clear speech, levelled and with its range narrowed (`sound`), the video is copied when it is H.264, else converted to H.264 no taller than `max_height` (HDR tone-mapped),
unless the browser said it plays the file's own video (`plex_copy`: the player sends what MediaCapabilities says it decodes), when a
second copy, `<id>~native`, keeps it (4K HEVC HDR as it is). Measured on the LAN (2026-11-14): the first segment 0.3 s after the start
when copied, 2.7 s when a 4K HEVC episode is converted to 1080p H.264 (about 4 times real time); a whole copied film at the link's 117 MB/s.

Fetches run in background threads of the server process, one per video, at most `MAX_RUNNING` at a time; a play of a video already being fetched
joins it. A fetch can stop on purpose once `until` seconds are listed: a prefetch of a video's start (prefetch.py), kept as a partial copy
(cache.keep_prefix) and fetched whole from the same formats when it is played (see cache.py's notes). A play of a video whose prefetch is
running lets it carry on to the end instead. Prefetches do not count against `MAX_RUNNING`. The pipes need file descriptors passed by number, which Windows lacks, so fetching from YouTube runs on Linux and macOS only (CAN_PASS_FDS); an iPlayer fetch has no pipes and runs anywhere."""

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from strata_python import oslib, streaming
from strata_python.files import write_json_atomic

from tubes import cache, catalogue, db, iplayer, loudness, oak, plex, settings, ytdlp
from tubes.db import Row
from tubes.shape import Json, arr

CAN_PASS_FDS = (
    not oslib.WIN
)  # subprocess pass_fds (an inherited pipe by number, read by ffmpeg as pipe:<fd>) is POSIX only

MAX_RUNNING = 3
ATTEMPTS = 2  # a download that fails is run once more before the copy is marked failed (most failures are passing: a retry by hand worked)
STALL_SECONDS = 120  # a fetch whose playlist has not grown for this long is stopped
POLL_SECONDS = 1.0
LOG = "fetch.log"
FAILED_LOGS = "failed-fetches"  # under the data folder: the last failed fetch's log per video, for finding out why
INFO = "probe.json"  # the probe yt-dlp's downloads reuse; never served (cache.FILE_NAME), deleted when the fetch ends

_lock = threading.Lock()
_running: dict[str, "Job"] = {}  # video_id -> Job
Chosen = tuple[Json, Json, Json, bool]  # (probe, video format, audio format, signed in)


class FetchError(RuntimeError):
    """A fetch cannot start; the message says why, in a sentence."""


class Job:
    def __init__(self, video_id: str, until: float | None = None, prefer: Row | None = None) -> None:
        self.video_id, self.cancelled = video_id, False
        self.procs: list[subprocess.Popen[bytes]] = []
        self.thread: threading.Thread | None = None
        self.log_from = (
            0  # where this attempt's lines start in fetch.log (attempts); its reason is read from there only
        )
        self.until = (
            until  # stop once this many seconds are listed (a prefetch); None: the whole video (a play sets it so)
        )
        self.length = until  # the prefetch's length, kept when a play clears `until`
        self.reached = False  # it stopped there on purpose
        self.wanted = False  # a play came after it stopped there: fetch the whole video once the prefix is kept
        self.prefer = prefer  # {video, audio}: the format ids a kept prefix was cut from, which this fetch must use too
        self.auto_client = (
            until is not None or prefer is not None
        )  # prefetches and prefix upgrades let yt-dlp choose the client; cold plays try player_client first
        self.ended = threading.Event()  # set once it has left `_running` (cancel waits for it: a prefetch runs in the prefetcher's thread, not its own)

    def stop(self, cancel: bool = True) -> None:
        self.cancelled = self.cancelled or cancel
        for p in self.procs:
            if p.poll() is None:
                oslib.kill_tree(p.pid)


def hls_command(out_name: str = cache.PLAYLIST, video_fd: int = 3, audio_fd: int = 4) -> list[str]:
    """ffmpeg reading video from fd `video_fd` and audio from fd `audio_fd`, copying both into growing fMP4 HLS in the working folder."""
    return [
        settings.get("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        f"pipe:{video_fd}",
        "-i",
        f"pipe:{audio_fd}",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c",
        "copy",
        *streaming.event_hls_args(out_name),
    ]


def direct_command(url: str, out_name: str = cache.PLAYLIST) -> list[str]:
    """ffmpeg reading one muxed HLS stream itself (an iPlayer episode), copying it into growing fMP4 HLS in the working folder."""
    return [
        settings.get("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        url,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-bsf:a",
        "aac_adtstoasc",
        *streaming.event_hls_args(out_name),
    ]


def stream_command(fmt_id: object, info_path: str, signed_in: bool = False, auto_client: bool = False) -> list[str]:
    return [
        *ytdlp.base_command(signed_in, auto_client),
        "--no-part",
        "-f",
        str(fmt_id),
        "--load-info-json",
        info_path,
        "-o",
        "-",
    ]


def choose_once(url: str, signed_in: bool = False, prefer: Row | None = None, auto_client: bool = False) -> Chosen:
    """One probe and its streams: (info, video format, audio format, signed_in). With `prefer` ({video, audio} format ids, a kept prefix's),
    those formats when the probe offers both, whatever would be chosen otherwise."""
    info = ytdlp.probe(url, signed_in, auto_client=True) if auto_client else ytdlp.probe(url, signed_in)
    if prefer:
        ids = {f.get("format_id"): f for f in arr(info.get("formats"))}
        if prefer["video"] in ids and prefer["audio"] in ids:
            return info, ids[prefer["video"]], ids[prefer["audio"]], signed_in
    return (info, *ytdlp.choose_formats(arr(info.get("formats")), settings.get_int("max_height")), signed_in)


def same(chosen: Sequence[Any], prefer: Row | None) -> bool:
    """Whether a choice is a kept prefix's formats (True when there is none to match)."""
    return not prefer or (chosen[1].get("format_id"), chosen[2].get("format_id")) == (prefer["video"], prefer["audio"])


def choose_both(url: str, prefer: Row | None = None, auto_client: bool = False) -> Chosen:
    """With a signed-in browser set: probe signed out (the fast `visionos` client) and signed in at once. The signed-out answer wins when its
    streams have no ad wait (visionos played; about 1.3 s sooner); else the signed-in one; else, when the session cannot be read (browser
    signed out, keyring locked), the signed-out one with its wait. Running both costs neither any time (measured). With `prefer`, an answer
    that offers a kept prefix's formats goes before one that does not."""
    pool = ThreadPoolExecutor(2)
    try:
        out, inn = (
            pool.submit(choose_once, url, False, prefer, auto_client),
            pool.submit(choose_once, url, True, prefer, auto_client),
        )
        try:
            fast = out.result()
            if ytdlp.ad_wait(fast[0], fast[1], fast[2]) == 0 and same(fast, prefer):
                return fast
        except ytdlp.YtdlpError:
            fast = None
        try:
            slow = inn.result()
        except ytdlp.YtdlpError:
            if fast:
                return fast
            raise
        return fast if fast and same(fast, prefer) and not same(slow, prefer) else slow
    finally:
        pool.shutdown(wait=False)  # a probe that lost is left to finish on its own


def _choose(url: str, prefer: Row | None = None, auto_client: bool = False) -> tuple[Json, Json, Json, bool, bool]:
    """Probe the video and choose its streams: (info, video, audio, signed_in, auto_client). A failed probe tries once more letting yt-dlp choose."""

    def once(use_auto: bool) -> tuple[Json, Json, Json, bool, bool]:
        res = (
            choose_both(url, prefer, use_auto)
            if ytdlp.signed_in_available()
            else choose_once(url, prefer=prefer, auto_client=use_auto)
        )
        return (*res, use_auto)

    try:
        return once(auto_client)
    except ytdlp.YtdlpError:
        return once(True)


def choose(url: str, prefer: Row | None = None, auto_client: bool = False) -> Chosen:
    """Probe the video and choose its streams: (info, video format, audio format, signed_in). A probe without usable streams is tried once more letting yt-dlp choose."""
    return _choose(url, prefer, auto_client)[:4]


NATIVE = "~native"  # a Plex copy kept as the file has it (its HEVC, AV1, HDR), for a browser that decodes that; without it, one any browser plays (H.264)


def base_id(copy_id: str) -> str:
    """The library video a copy is of: a Plex video's native copy is `<id>~native` (see `plex_copy`)."""
    return copy_id[: -len(NATIVE)] if (copy_id or "").endswith(NATIVE) else copy_id


def platform(video_id: str) -> str:
    """Where a library video comes from (`youtube` when the library does not have it, as before there was a choice)."""
    with db.connect() as con:
        r = con.execute("SELECT platform, duration FROM videos WHERE id = ?", (base_id(video_id),)).fetchone()
    return (r[0] if r else None) or "youtube"


def browser_plays(codec: str | None, decodes: Iterable[str] | None) -> bool:
    """Whether a browser that says it decodes these (`decodes`: h264, hevc, av1, vp9, hdr...) plays a file's video as it is."""
    d = {x.lower() for x in decodes or []}
    return codec in d or (codec == "h264" and not d)


def plex_copy(video_id: str, decodes: Iterable[str] | None = None) -> str:
    """Which copy of a Plex video to fetch and play for a browser that decodes `decodes` (the player says, from MediaCapabilities): the
    native one (`<id>~native`, the file's own video, nothing converted but the sound) when the file's video is not H.264 and the browser
    decodes it, HDR included only when it says `hdr`; else the one any browser plays (`<id>`: H.264 as it is, or converted here). Each is
    a copy of its own in the cache. Any other video's copy is the video itself."""
    with db.connect() as con:
        r = con.execute("SELECT platform, hdr FROM videos WHERE id = ?", (video_id,)).fetchone()
    if not r or r[0] != "plex" or not decodes:
        return video_id
    m = plex.item(plex.rating_key(video_id), details=False)
    c = plex.codecs((m or {}).get("Media"))
    if (
        c["video"]
        and c["video"] != "h264"
        and browser_plays(c["video"], decodes)
        and (not r[1] or "hdr" in {x.lower() for x in decodes})
    ):
        return video_id + NATIVE
    return video_id


# What a Plex file's sound goes through as it is converted (measured on 5.1 and stereo films, 2026-12-07). Films are mixed for a cinema: the
# dialogue is in the centre channel, the gap between quiet speech and loud effects is far wider than a room at home wants (a 5.1 film
# measured 15 LU of range, 8 after this), and one film's whole level may be 16 dB under another's.
# - MIX: any layout is read as 5.1 (stereo stays in the front pair, mono lands in the centre) and mixed to stereo with the centre 3 dB over
#   the front pair, 6 dB more than the standard mix gives it, and the surrounds 3 dB under; stereo goes through unchanged; the LFE is
#   dropped.
# - The file is then brought to LEVEL_LUFS, from the loudness sampled before the fetch (loudness.sample), so every film meets the
#   compressor at the same level: a gentle one (2.5:1 above -21 dBFS) brings the loud parts towards the speech, then 7 dB of make-up gain
#   and a limiter at -1.5 dBFS. It comes out near -15 LUFS; loudness.py measures the whole result and gives the player the last step.
MIX = "aformat=channel_layouts=5.1,pan=stereo|FL=FL+1.414*FC+0.707*BL|FR=FR+1.414*FC+0.707*BR"
# Some films' sound starts well after the video (a file measured 14.7 s late). ffmpeg then writes the first sound at 0, so it plays that much
# early against the picture; padding the start with silence up to time 0 keeps every sound where the file puts it.
START = "aresample=async=1:first_pts=0"
LEVEL_LUFS = -16.0
LEVEL_RANGE_DB = (-12.0, 24.0)  # the most a file is brought down or up before the compressor


def sound(level: float | None) -> str:
    """The audio filters for a file whose mix is `level` LUFS loud (None, not known: taken as already at LEVEL_LUFS)."""
    low, high = LEVEL_RANGE_DB
    gain = 0.0 if level is None else min(max(LEVEL_LUFS - level, low), high)
    return ",".join(
        [
            START,
            MIX,
            f"volume={gain:.1f}dB",
            "acompressor=threshold=-21dB:ratio=2.5:attack=20:release=300:knee=6:makeup=7dB",
            "alimiter=limit=-1.5dB:level=false:attack=5:release=100",
        ]
    )


def plex_command(
    url: str,
    codec: str | None,
    native: bool,
    max_height: int,
    hdr: bool = False,
    out_name: str = cache.PLAYLIST,
    level: float | None = None,
) -> list[str]:
    """ffmpeg reading a Plex file (`url`, plex.file_url) into growing fMP4 HLS: its first video and first sound. The sound becomes stereo
    AAC through `sound(level)` (Chrome plays neither DTS nor AC-3); the video is copied when it is H.264 or the copy is `native` (HEVC is
    tagged `hvc1`, which Chrome needs in MP4), else converted here to H.264 whose short side is no more than `max_height` (an HDR file tone-mapped to SDR)."""
    copy = native or codec == "h264"
    if copy:
        video = ["-c:v", "copy"] + (["-tag:v", "hvc1"] if codec == "hevc" else [])
    else:
        video = [
            "-vf",
            streaming.video_filters(max_height, hdr=hdr),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-g",
            "96",
            "-keyint_min",
            "96",
            "-sc_threshold",
            "0",
        ]
    return [
        settings.get("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-headers",
        plex.headers(),
        "-i",
        url,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        *video,
        "-af",
        sound(level),
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-b:a",
        "192k",
        *streaming.event_hls_args(out_name),
    ]


def source_url(video_id: str) -> tuple[str, str]:
    """(platform, the link to fetch from) for a library video, or FetchError when its id cannot be one (it goes on a command line)."""
    where = platform(video_id)
    if where == "plex":
        with db.connect() as con:
            r = con.execute("SELECT source FROM videos WHERE id = ?", (base_id(video_id),)).fetchone()
        try:
            return where, plex.file_url(r[0] if r else None)
        except plex.PlexError as e:
            raise FetchError(str(e)) from None
    if where == "oak":  # the address is asked when the fetch runs (`_run_oak`): a copy already here needs no Oak
        with db.connect() as con:
            r = con.execute("SELECT source FROM videos WHERE id = ?", (video_id,)).fetchone()
        if not r or not oak.SLUG.match(r[0] or ""):
            raise FetchError(f"{video_id!r} is not an Oak lesson.")
        return where, r[0]
    if where == "iplayer":
        if not iplayer.PID.match(video_id or ""):
            raise FetchError(f"{video_id!r} is not an iPlayer episode id.")
        return where, iplayer.episode_url(video_id)
    try:
        return where, ytdlp.watch_url(video_id)
    except ytdlp.YtdlpError as e:
        raise FetchError(str(e)) from None


def iplayer_stream(video_id: str, url: str, max_height: int) -> tuple[str, str]:
    """(stream URL, label) for an iPlayer episode: iplayer.stream, else yt-dlp's best muxed HLS stream (see the module's notes); raises
    IplayerError with iPlayer's reason when neither has one."""
    try:
        s = iplayer.stream(video_id, max_height)
        return s["url"], s["label"]
    except iplayer.IplayerError as e:
        if "only plays in the UK" in str(e) or "no longer offers" in str(e):
            raise
        first = e
    try:
        info = ytdlp.probe(url)
    except ytdlp.YtdlpError:
        raise first from None
    muxed = [
        f
        for f in arr(info.get("formats"))
        if f.get("vcodec") not in (None, "none")
        and f.get("acodec") not in (None, "none")
        and (f.get("protocol") or "").startswith("m3u8")
        and (f.get("height") or 0) <= max_height
        and f.get("url")
    ]
    if not muxed:
        raise first
    best = max(muxed, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
    return best["url"], f"{best.get('height')}p H.264 + AAC (yt-dlp)"


def running(prefetches: bool = True) -> list[str]:
    """The videos being fetched (without the prefetches of a start, unless asked)."""
    with _lock:
        return sorted(v for v, j in _running.items() if prefetches or j.until is None)


def start(
    video_id: str,
    title: str | None = None,
    channel: str | None = None,
    background: bool = True,
    until: float | None = None,
) -> Row:
    """Make sure the video is fetched or being fetched; returns its cache status. Raises FetchError when it cannot start. `title` and `channel`
    are what the library calls it, kept with the copy for the Cache screen. With `until` (seconds), only the start is fetched and kept as a
    partial copy (a prefetch); without it, a partial copy is fetched whole from its prefix (see the module's notes)."""
    where, url = source_url(video_id)
    with _lock:
        if video_id in _running:
            job = _running[video_id]
            if until is None and job.until is not None:
                job.until = None
                job.wanted = job.reached  # a play: carry on to the end
            return cache.status(video_id)
        st = cache.status(video_id)
        if st["state"] == "ready" and st["complete"]:
            return (
                st  # a ready row whose files are gone (the cache folder moved, or was cleared by hand) is fetched again
            )
        if st["state"] == "partial" and until is not None:
            return st
        if where == "youtube" and not CAN_PASS_FDS:
            raise FetchError("Fetching needs Linux or macOS.")  # an iPlayer fetch passes no pipes
        if until is None and sum(1 for j in _running.values() if j.until is None) >= MAX_RUNNING:
            raise FetchError(f"{MAX_RUNNING} videos are already being fetched; try again when one finishes.")
        prefer = cache.prefix(video_id) if st["state"] == "partial" and st["playable"] else None
        job = _running[video_id] = Job(video_id, until, prefer)
        if prefer:
            cache.resume(video_id, cache.stamp())
        else:
            cache.begin(video_id, cache.stamp(), title, channel)
    run = dict(iplayer=_run_iplayer, plex=_run_plex, oak=_run_oak).get(where, _run)
    if not background:
        run(job, url)
        return cache.status(video_id)
    job.thread = threading.Thread(target=run, args=(job, url), name=f"fetch-{video_id}", daemon=True)
    job.thread.start()
    return cache.status(video_id)


def cancel(video_ids: Iterable[str]) -> None:
    """Stop the fetches of these videos (used before their copies are deleted)."""
    with _lock:
        jobs = [_running[v] for v in video_ids if v in _running]
    for j in jobs:
        j.stop()
    for j in jobs:
        j.ended.wait(timeout=30)


def _run(job: Job, url: str) -> None:
    """Probe, choose the streams, run the pipeline, record the result, then trim the cache. Never raises: a failure is recorded on the video's copy."""
    error = None
    kept = 0
    try:
        info, video, audio, signed_in, job.auto_client = _choose(url, job.prefer, job.auto_client)
        if not same(
            (info, video, audio), job.prefer
        ):  # YouTube no longer offers the prefix's formats: start again without it
            note(job.video_id, "[tubes] the kept start's formats are not offered now; fetching from scratch")
            cache.begin(job.video_id, cache.stamp())
            job.prefer = None
        cache.set_formats(job.video_id, ytdlp.describe(video, audio))
        if job.cancelled:
            return  # deleted while probing: start nothing (finally records it as stopped)
        info_path = os.path.join(cache.folder(job.video_id), INFO)
        write_json_atomic(info_path, info, indent=None)
        error = attempts(
            job,
            lambda: pipeline(job, info_path, video["format_id"], audio["format_id"], info.get("duration"), signed_in),
        )
        if not error and job.reached:
            kept = keep_start(job, dict(video=video["format_id"], audio=audio["format_id"]))
    except ytdlp.YtdlpError as e:
        error = str(e)
    except OSError as e:
        error = f"Could not start the fetch: {e}"
    finally:
        if job.cancelled and not error:
            error = "The fetch was stopped."
        with contextlib.suppress(OSError):
            os.remove(os.path.join(cache.folder(job.video_id), INFO))  # its stream URLs expire within hours anyway
        if error:
            keep_log(job.video_id, error)
        if not kept:
            cache.finish(job.video_id, cache.stamp(), error)
        with _lock:
            _running.pop(job.video_id, None)
        job.ended.set()
    if not error:
        loudness.ensure(job.video_id)  # whole or a prefetched start: measured now, so its next play starts at its level
    if ytdlp.says_blocked(error):
        catalogue.mark_blocked(job.video_id)  # not offered in this country: hidden until a fetch succeeds
    elif ytdlp.says_gone(error):
        catalogue.mark_gone(job.video_id)  # hidden from the lists until a recheck or a later fetch finds it
    if not error:
        catalogue.mark_found(job.video_id)
        cache.evict(cache.utcnow())
    whole_after(job)


def keep_start(job: Job, formats: Row) -> float:
    """A prefetch that stopped at its length: keep the start as a partial copy (cache.keep_prefix); returns non-zero, so the copy is not finished as well."""
    with _lock:
        if job.until is None:
            job.wanted = True  # a play came while it stopped
    return cache.keep_prefix(job.video_id, job.length or 0.0, cache.stamp(), formats) or -1


def whole_after(job: Job) -> None:
    """Played as the prefetch stopped: now fetch it whole."""
    if not job.wanted:
        return
    try:
        start(job.video_id)
    except FetchError as e:
        print(f"tubes: fetching {job.video_id} after its start was kept failed: {e}", file=sys.stderr, flush=True)


def _run_iplayer(job: Job, url: str) -> None:
    """As `_run`, for an iPlayer episode: choose its stream, then ffmpeg alone (see the module's notes). Its stream's label stands for the
    formats a kept start was cut from: the same episode's same variant cuts the same segments (measured, 2026-11-13)."""
    error = None
    kept = 0
    try:
        with db.connect() as con:
            r = con.execute("SELECT duration FROM videos WHERE id = ?", (job.video_id,)).fetchone()
        stream_url, label = iplayer_stream(job.video_id, url, settings.get_int("max_height"))
        if job.prefer and (job.prefer["video"], job.prefer["audio"]) != (
            label,
            label,
        ):  # another variant now: start again without the kept start
            note(job.video_id, "[tubes] the kept start's stream is not offered now; fetching from scratch")
            cache.begin(job.video_id, cache.stamp())
            job.prefer = None
        cache.set_formats(job.video_id, label)
        if not job.cancelled:
            error = attempts(job, lambda: direct_pipeline(job, stream_url, r[0] if r else None))
        if not error and job.reached:
            kept = keep_start(job, dict(video=label, audio=label))
    except iplayer.IplayerError as e:
        error = str(e)
    except OSError as e:
        error = f"Could not start the fetch: {e}"
    finally:
        if job.cancelled and not error:
            error = "The fetch was stopped."
        if error:
            keep_log(job.video_id, error)
        if not kept:
            cache.finish(job.video_id, cache.stamp(), error)
        with _lock:
            _running.pop(job.video_id, None)
        job.ended.set()
    if not error:
        loudness.ensure(job.video_id)  # whole or a prefetched start: measured now, so its next play starts at its level
    if not error:
        catalogue.mark_found(job.video_id)
        cache.evict(cache.utcnow())
    whole_after(job)


def sampled(job: Job, url: str, duration: float | None) -> float | None:
    """The file's loudness for `sound`, sampled before it is fetched; None when videos are not being evened out (`loudness_on`) or it
    cannot be told. The sampling ffmpeg is the job's while it runs, so stopping the job stops it."""
    if settings.get("loudness_on") != "true" or job.cancelled:
        return None
    mine: list[subprocess.Popen[bytes]] = []

    def started(proc: subprocess.Popen[bytes]) -> None:
        mine.append(proc)
        job.procs.append(proc)
        if job.cancelled:
            job.stop()

    try:
        return loudness.sample(url, plex.headers(), duration, MIX, started)
    finally:
        for proc in mine:  # the fetch's outcome is read from the processes left (direct_pipeline)
            job.procs.remove(proc)


def _run_plex(job: Job, url: str) -> None:
    """As `_run`, for a Plex file: ffmpeg alone, reading it from Plex (see `plex_command`); what it does to the file is the copy's formats."""
    error = None
    try:
        vid = base_id(job.video_id)
        with db.connect() as con:
            r = con.execute("SELECT duration, hdr FROM videos WHERE id = ?", (vid,)).fetchone()
        m = plex.item(plex.rating_key(vid), details=False)
        if m is None:
            raise plex.PlexError("Plex no longer has this item.")
        c = plex.codecs(m.get("Media"))
        native = job.video_id.endswith(NATIVE)
        copy = native or c["video"] == "h264"
        cache.set_formats(
            job.video_id,
            f"{c['video'] or '?'} {'copied' if copy else 'converted to H.264'}, {c['audio'] or '?'} converted to stereo AAC (Plex {c['container'] or 'file'})",
        )
        level = sampled(job, url, r[0] if r else None)
        cmd = plex_command(url, c["video"], native, settings.get_int("max_height"), hdr=bool(r and r[1]), level=level)
        if not job.cancelled:
            error = attempts(job, lambda: direct_pipeline(job, url, r[0] if r else None, cmd))
    except plex.PlexError as e:
        error = str(e)
    except OSError as e:
        error = f"Could not start the fetch: {e}"
    finally:
        if job.cancelled and not error:
            error = "The fetch was stopped."
        error = plex.redact(error)  # the token is sent as a header, but an error is shown to browsers: never with it
        if error:
            keep_log(job.video_id, error)
        cache.finish(job.video_id, cache.stamp(), error)
        with _lock:
            _running.pop(job.video_id, None)
        job.ended.set()
    if not error:
        loudness.ensure(job.video_id)
        cache.evict(cache.utcnow())


def _run_oak(job: Job, slug: str) -> None:
    """As `_run`, for an Oak lesson: ffmpeg alone, copying the MP4 the API points to."""
    error = None
    try:
        with db.connect() as con:
            r = con.execute("SELECT duration FROM videos WHERE id = ?", (job.video_id,)).fetchone()
        url = oak.location(slug)
        if url is None:
            raise oak.OakError("Oak no longer gives this lesson's video.")
        cache.set_formats(job.video_id, "H.264 + AAC (Oak MP4)")
        if not job.cancelled:
            error = attempts(job, lambda: direct_pipeline(job, url, r[0] if r else None))
    except oak.OakError as e:
        error = str(e)
    except OSError as e:
        error = f"Could not start the fetch: {e}"
    finally:
        if job.cancelled and not error:
            error = "The fetch was stopped."
        if error:
            keep_log(job.video_id, error)
        cache.finish(job.video_id, cache.stamp(), error)
        with _lock:
            _running.pop(job.video_id, None)
        job.ended.set()
    if not error:
        loudness.ensure(job.video_id)
        cache.evict(cache.utcnow())


def attempts(job: Job, run: Callable[[], str | None]) -> str | None:
    """Run one download (`pipeline` or `direct_pipeline`) up to ATTEMPTS times, until it completes or is stopped; returns the last one's reason.
    A retry reuses the probe and the same streams, so ffmpeg cuts the same segments under the same names: it rewrites the playlist and
    overwrites the files in place while the player keeps playing what had arrived. Both runs write to the one fetch.log, the failure noted."""
    attempt = 1
    while True:
        try:
            job.log_from = os.path.getsize(os.path.join(cache.folder(job.video_id), LOG))
        except OSError:
            job.log_from = 0
        error = run()
        if not retryable(job, error) or attempt >= ATTEMPTS:
            return error
        note(job.video_id, f"[tubes] attempt {attempt} failed: {error}; trying again")
        job.procs = []  # the finished processes; a stop now reaches only the new ones
        attempt += 1


def retryable(job: Job, error: str | None) -> bool:
    """Whether a failed download is worth one more run: not stopped, not stalled (that already waited two minutes), not YouTube saying no."""
    return (
        bool(error)
        and not job.cancelled
        and not error.startswith("Nothing arrived")
        and not ytdlp.says_gone(error)
        and not ytdlp.says_blocked(error)
    )


def note(video_id: str, line: str) -> None:
    """Add a line of our own to the fetch's log, between one run's output and the next."""
    try:
        with open(os.path.join(cache.folder(video_id), LOG), "a", encoding="utf8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def keep_log(video_id: str, error: str) -> None:
    """Before a failed copy's folder is deleted (cache.finish), keep its log as `failed-fetches/<id>.log` and say why in the server's log."""
    print(f"tubes: fetching {video_id} failed: {error}", file=sys.stderr, flush=True)
    path = os.path.join(cache.folder(video_id), LOG)
    if not os.path.exists(path):
        return  # it failed before a download ran: the reason is on the copy and in the server's log
    note(video_id, f"[tubes] failed: {error}")
    try:
        keep = os.path.join(settings.data_dir(), FAILED_LOGS)
        os.makedirs(keep, exist_ok=True)
        shutil.copyfile(path, os.path.join(keep, cache.folder_name(video_id) + ".log"))
    except OSError:
        pass


def direct_pipeline(job: Job, url: str, duration: float | None = None, command: list[str] | None = None) -> str | None:
    """Run ffmpeg on one stream (`direct_command`, or this `command`) until it ends; returns None when the playlist is complete, else the reason it is not (as `pipeline`)."""
    out = cache.folder(job.video_id)
    with open(os.path.join(out, LOG), "ab") as log:
        job.procs.append(
            subprocess.Popen(
                command or direct_command(url), cwd=out, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log
            )
        )
        if job.cancelled:
            job.stop()
        stalled = not job.cancelled and watch(job)
    return outcome(job, [p.wait() for p in job.procs], stalled, duration)


def pipeline(
    job: Job,
    info_path: str,
    video_fmt: object,
    audio_fmt: object,
    duration: float | None = None,
    signed_in: bool = False,
) -> str | None:
    """Run yt-dlp x2 into ffmpeg until all three end; returns None when the playlist is complete, else the reason it is not."""
    out = cache.folder(job.video_id)
    rv, wv = os.pipe()
    ra, wa = os.pipe()
    with (
        tempfile.TemporaryDirectory(prefix="tubes-frag-", ignore_cleanup_errors=True) as tmp,
        open(os.path.join(out, LOG), "ab") as log,
    ):
        try:
            ff = subprocess.Popen(
                hls_command(video_fd=rv, audio_fd=ra),
                cwd=out,
                pass_fds=(rv, ra),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
            job.procs.append(ff)
            for fmt, pipe, part in ((video_fmt, wv, "video"), (audio_fmt, wa, "audio")):
                # yt-dlp writes each fragment of a fragmented format to a file in its working folder while streaming to stdout,
                # under the same name (`--Frag1`) whatever the video or stream: each gets a folder of its own
                scratch = os.path.join(tmp, part)
                os.mkdir(scratch)
                job.procs.append(
                    subprocess.Popen(
                        stream_command(fmt, os.path.abspath(info_path), signed_in, job.auto_client),
                        cwd=scratch,
                        stdin=subprocess.DEVNULL,
                        stdout=pipe,
                        stderr=log,
                    )
                )
        except OSError:
            job.stop()
            raise
        finally:
            for fd in (rv, wv, ra, wa):
                os.close(
                    fd
                )  # the children hold their own copies; ours would keep the pipes open and ffmpeg would never see the end
        if job.cancelled:
            job.stop()  # a stop that came while they were starting saw only some of them
        stalled = not job.cancelled and watch(job)
        codes = [p.wait() for p in job.procs]
    return outcome(job, codes, stalled, duration)


def outcome(job: Job, codes: list[int], stalled: bool, duration: float | None) -> str | None:
    """Why the copy the processes made is not complete (None when it is, or when it stopped on purpose at `until`), from their exit codes, the log and the playlist."""
    out = cache.folder(job.video_id)
    if job.reached:
        return None
    if stalled:
        return f"Nothing arrived for {STALL_SECONDS} s, so the fetch was stopped."
    if job.cancelled:
        return "The fetch was stopped."
    if any(codes):
        with open(os.path.join(out, LOG), "rb") as f:
            f.seek(job.log_from)
            why = ytdlp.last_error(
                f.read().decode("utf8", "replace")
            )  # this attempt's lines: an earlier one's ERROR would win
        return why or f"The fetch failed (exit codes {codes})."
    pl = cache.read_playlist(job.video_id)
    if not pl["complete"] or pl["segments"] == 0:
        return "The fetch ended before the video was complete."
    if duration and pl["seconds"] < duration - max(10, duration * 0.05):
        return f"Only {pl['seconds']:.0f} s of {duration:.0f} s arrived."
    return None


def watch(job: Job, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Wait for the processes to end; stop them if the playlist stops growing for STALL_SECONDS. Returns True when it stalled."""
    last_size, last_change = -1, clock()
    while any(p.poll() is None for p in job.procs):
        if job.cancelled:
            job.stop()
            return False
        until = job.until  # read once: a play may clear it meanwhile
        if until is not None and cache.covered(job.video_id) >= until:
            with _lock:
                if job.until is not None:
                    job.reached = True  # under the lock: a play that comes now lets it carry on instead
            if job.reached:
                job.stop(cancel=False)
                return False
        size = cache.folder_bytes(cache.folder(job.video_id))
        if size != last_size:
            last_size, last_change = size, clock()
        elif clock() - last_change > STALL_SECONDS:
            job.stop(cancel=False)
            return True
        sleep(
            POLL_SECONDS if job.until is None else POLL_SECONDS / 4
        )  # a prefetch arrives in a second or two: stop it close to its length
    return False


def ffmpeg_version() -> str | None:
    """ffmpeg's version line, or None when it cannot be run."""
    try:
        p = subprocess.run([settings.get("ffmpeg"), "-version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ((p.stdout.splitlines() or [""])[0].strip() or None) if p.returncode == 0 else None
