// Telling a wait for the download from a stall, and getting out of a stall.
//
// A copy plays while it is fetched, so the playhead can reach the end of what is on disk and wait: that is not a fault, the download
// is ahead of playback 20-50 times over and the wait is seconds. A stall is the other case: the playhead is stuck although the server's
// copy lists more than a couple of seconds past it. It happened after a prefetched start played through (the player had the start's
// playlist and its buffered video, and never took the rest of the copy). The engine's own quiet recoveries (strata-react/hls) did not
// cover it, so the page watches the <video> itself: stuck for STALL_MS with the copy ahead means the player is rebuilt, as a new
// attach to the same stream starting a little before where it stopped (WatchScreen's `recoveries`), up to MAX_RECOVERIES times, each
// reported to the server's log (POST /api/videos/{id}/stall) so the cause can be read afterwards. `StallWatch` and `playbackOf` are
// pure so the timing is tested without a browser; `useStallWatch` is the thin part that reads the element once a second.
import { useEffect, useRef, useState } from 'react'
import type { Stream } from '../api'

/** How long the playhead may stand still, with the copy ahead of it, before the player is rebuilt. */
export const STALL_MS = 6000
/** How many seconds of copy past the playhead make a wait a stall rather than waiting for the download. */
export const AHEAD = 2
/** How many times a play is rebuilt before the page stops trying and says so. */
export const MAX_RECOVERIES = 5
/** How far before where it stopped a rebuilt player starts, so the first frame is one it can decode from. */
export const BACK_UP = 1
/** How often the element is read. */
export const TICK_MS = 1000

/** What the playhead is doing: `moving` (or paused), `buffering` (standing still for a moment), `waiting` (standing still at the end of what
 *  is fetched), `stalled` (standing still too long with the copy ahead). */
export type Verdict = 'moving' | 'buffering' | 'waiting' | 'stalled'

export type Sample = { time: number; paused: boolean; ended: boolean; now: number }

/** Follows the playhead from one reading to the next and says how long it has stood still. */
export class StallWatch {
  private since: number | null = null
  private last: number | null = null

  /** Take a reading; returns how many milliseconds the playhead has stood still while it should be playing (0: it moves, or is paused). */
  observe(s: Sample): number {
    const moved = this.last === null || Math.abs(s.time - this.last) > 0.05
    this.last = s.time
    if (s.paused || s.ended || moved) { this.since = null; return 0 }
    this.since ??= s.now
    return s.now - this.since
  }

  /** Forget what was seen (the player was rebuilt). */
  reset() { this.since = null; this.last = null }
}

/** Whether the copy on the server reaches past the playhead. */
export const copyAhead = (copy: Pick<Stream, 'seconds' | 'complete'>, time: number) => copy.complete || copy.seconds > time + AHEAD

/** The verdict for a playhead that has stood still for `stuckMs`. */
export function verdictOf(stuckMs: number, time: number, copy: Pick<Stream, 'seconds' | 'complete'>): Verdict {
  if (stuckMs < 1500) return 'moving'                     // a frame or two of buffering is not worth a word
  if (!copyAhead(copy, time)) return 'waiting'
  return stuckMs >= STALL_MS ? 'stalled' : 'buffering'
}

/** What the player is doing, in words, for the stats panel: one of the states a play goes through from a prefetched start to a whole copy.
 *  `started` is the play's first answer (its `segments` say a prefetched start was found), `s` the copy's progress now, `time` the playhead,
 *  `recoveries` how many times the player was rebuilt. */
export function playbackOf(started: Stream, s: Stream, time: number, verdict: Verdict, recoveries: number): string {
  const again = recoveries ? ` (rebuilt ${recoveries} ${recoveries === 1 ? 'time' : 'times'})` : ''
  if (verdict === 'stalled') return recoveries >= MAX_RECOVERIES ? `Stalled: stopped trying${again}` : `Stalled: reconnecting${again}`
  if (verdict === 'waiting') return `Waiting for the download to catch up${again}`
  if (verdict === 'buffering') return `Buffering${again}`
  if (s.complete) return `Playing the saved copy${again}`
  const prefetched = started.state !== 'ready' && started.segments > 0
  if (prefetched && time < started.seconds - AHEAD) return `Playing the prefetched start, downloading the rest${again}`
  if (prefetched && time < started.seconds + AHEAD) return `Moving on from the prefetched start${again}`
  return `Playing while it downloads${again}`
}

/** Reads the <video> once a second: the playhead, how long it has stood still, the verdict. When it is `stalled` and fewer than
 *  MAX_RECOVERIES rebuilds have been made, calls `recover(time)` once (the caller rebuilds the player, which resets this). */
export function useStallWatch(
  get: () => HTMLVideoElement | null, copy: Stream, recoveries: number, recover: (time: number, report: { buffered: [number, number][]; readyState: number }) => void,
): { time: number; verdict: Verdict } {
  const [now, setNow] = useState<{ time: number; verdict: Verdict }>({ time: 0, verdict: 'moving' })
  const watch = useRef(new StallWatch())
  const latest = useRef({ copy, recoveries, recover })
  latest.current = { copy, recoveries, recover }
  useEffect(() => {
    const timer = setInterval(() => {
      const el = get()
      if (!el) return
      const time = el.currentTime
      const stuck = watch.current.observe({ time, paused: el.paused, ended: el.ended, now: Date.now() })
      const l = latest.current
      const verdict = verdictOf(stuck, time, l.copy)
      setNow(n => (n.verdict === verdict && Math.abs(n.time - time) < 0.5 ? n : { time, verdict }))
      if (verdict === 'stalled' && l.recoveries < MAX_RECOVERIES) {
        watch.current.reset()
        const buffered: [number, number][] = []
        for (let i = 0; i < el.buffered.length && i < 20; i++) buffered.push([el.buffered.start(i), el.buffered.end(i)])
        l.recover(time, { buffered, readyState: el.readyState })
      }
    }, TICK_MS)
    return () => clearInterval(timer)
  }, [get])
  return now
}
