// Breaks: every so often the Watch page pauses the video and shows another page over it, such as a short
// game, until that page says it is done. Tubes knows nothing of the page: Admin > Settings > Breaks gives a
// link (an http(s) link or a path on this server), the minutes of playing between breaks and the longest a
// break lasts (settings break_*, read through GET /api/break).
//
// - The clock counts seconds of playing, not of the page being open: a paused video, a menu left open or a
//   seek adds nothing (the same rule as progress.ts: steps of up to MAX_STEP between two `timeupdate`s). It
//   is kept in this browser across videos and reloads (localStorage), so moving between short videos does
//   not put a break off; each screen that watches gets its own. It starts again from 0 after each break.
// - The break is drawn in the player's `overlay`, the picture's own box, so it is the size of the video and
//   stays in full screen. In full screen (fullScreen.ts) it takes the whole screen instead (tube.css, `.tube-break`): the player's
//   controls and the bars round it are covered, and the one button left leaves full screen. The frame stays the same element either
//   way, so leaving does not load its page again. While it is up the video is paused, and a play from the controls or the keys is
//   paused again at once.
// - The page ends it with `window.parent.postMessage({ type: 'tubes:done' }, '*')`. Only a message from the
//   frame itself, from the origin of the configured link, counts. There is no close button, or a break would
//   be one tap from skipped; the time limit ends a break whose page never says so (it failed to load, the
//   server it is on is down), so a broken page cannot hold the video for good.
// - Break now (under the player while breaks are on) brings the next break forward: it starts at once, and
//   ending it starts the clock again from 0 as any break does. It counts down the playing time left to the
//   next break (`left`), which stands still while the video is paused, as the clock does.
// - The pointer, which a full screen hides while a video plays, is shown from NOTICE seconds before a break until it ends, and the
//   break's page takes the focus once it has loaded: without both, the pointer stayed unseen over the page until a click.
import { Minimize } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import type { Break, BreakEvent } from '../api'
import { setAppFull, useAppFull, useKeepPointer } from './fullScreen'
import { MAX_STEP } from './progress'

/** Where this browser keeps the seconds played since the last break. */
export const PLAYED_KEY = 'tubes.break.played'
/** The seconds of playing before a break from which the pointer stays on screen. */
export const NOTICE = 10
/** The message a break's page sends its parent when it is done. */
export const DONE = 'tubes:done'

/** The seconds played since the last break, as this browser kept them (0 when it kept none, or cannot keep any). */
export function readPlayed(): number {
  try {
    const n = Number(localStorage.getItem(PLAYED_KEY))
    return Number.isFinite(n) && n > 0 ? n : 0
  } catch { return 0 }      // storage refused (a private window, blocked site data): the clock starts at 0 on each page
}

export function writePlayed(seconds: number) {
  try { localStorage.setItem(PLAYED_KEY, String(Math.round(seconds))) } catch { /* as readPlayed: kept for this page only */ }
}

/** The origin a break's page answers from (a path is on this server), or null for a link that cannot be parsed: the server refuses
 *  those, but a frame that throws would also lose its time limit, so nothing answers it and the limit ends the break. */
export function pageOrigin(url: string, base = document.baseURI): string | null {
  try { return new URL(url, base).origin } catch { return null }
}

/** Whether `e` is the break's page saying it is done: from that frame, from the page's origin, with the done message. */
export function isDone(e: MessageEvent, frame: Window | null | undefined, origin: string | null): boolean {
  const data: unknown = e.data
  return !!frame && origin !== null && e.source === frame && e.origin === origin && typeof data === 'object' && data !== null && (data as { type?: unknown }).type === DONE
}

/** Counts seconds of playing: a step from one place to the next counts if it is forward and no longer than MAX_STEP. */
export class PlayClock {
  private last: number | null = null
  constructor(public played: number) {}

  /** The playhead is at `t` while playing. */
  advance(t: number) {
    if (this.last !== null && t >= this.last && t - this.last <= MAX_STEP) this.played += t - this.last
    this.last = t
  }

  /** The playhead jumped, or playing stopped: the next step starts at `t`. */
  jump(t: number) {
    this.last = t
  }
}

/** The break for the video in `ref`: whether one is up, the seconds of playing `left` before the next, `start` to take it now, and `end`
 *  to finish it (the clock starts again; the video plays on if the page said it is done, and stays paused when the time limit ended the break). */
export function useBreak(ref: RefObject<HTMLVideoElement | null>, b: Break | undefined, report?: (e: BreakEvent) => void): { due: boolean; left: number; start: () => void; end: (how?: 'done' | 'limit') => void } {
  const [due, setDue] = useState(false)
  const [played, setPlayed] = useState(0)                         // whole seconds, for the countdown: the clock itself keeps fractions
  const dueRef = useRef(false)
  const wasPlaying = useRef(false)                          // whether the video was playing when the break began: only then does it play again after
  const reportRef = useRef(report)
  reportRef.current = report
  const clock = useRef<PlayClock | null>(null)
  const url = b?.url, seconds = (b?.minutes ?? 0) * 60
  useEffect(() => {
    if (!url || !seconds) return
    const video = ref.current!
    const c = (clock.current = new PlayClock(readPlayed()))
    c.jump(video.currentTime)
    let kept = Math.round(c.played)
    setPlayed(kept)
    const keep = () => { if (Math.round(c.played) !== kept) { writePlayed((kept = Math.round(c.played))); setPlayed(kept) } }
    const onTime = () => {
      if (dueRef.current) return
      if (video.paused || video.seeking) return c.jump(video.currentTime)
      c.advance(video.currentTime)
      keep()
      if (c.played >= seconds) { dueRef.current = true; wasPlaying.current = true; setDue(true); video.pause(); reportRef.current?.({ event: 'start', position: video.currentTime }) }
    }
    const onJump = () => c.jump(video.currentTime)
    const onPlay = () => { if (dueRef.current) video.pause() }      // the controls or a key cannot play through a break
    video.addEventListener('timeupdate', onTime)
    video.addEventListener('seeking', onJump)
    video.addEventListener('pause', onJump)
    video.addEventListener('play', onPlay)
    return () => {
      video.removeEventListener('timeupdate', onTime)
      video.removeEventListener('seeking', onJump)
      video.removeEventListener('pause', onJump)
      video.removeEventListener('play', onPlay)
      keep()
    }
  }, [ref, url, seconds])
  const start = useCallback(() => {
    const video = ref.current!
    dueRef.current = true
    wasPlaying.current = !video.paused
    setDue(true)
    video.pause()
    reportRef.current?.({ event: 'start', position: video.currentTime, how: 'button' })
  }, [ref])
  const end = useCallback((how: 'done' | 'limit' = 'done') => {
    dueRef.current = false
    setDue(false)
    clock.current!.played = 0                        // a break is only due once the clock runs
    writePlayed(0)
    setPlayed(0)
    const video = ref.current!
    const ended = (resumed: boolean) => reportRef.current?.({ event: 'end', position: video.currentTime, resumed, how })
    // A video paused before the break stays paused; a browser that refuses leaves it with its play button. The log says which happened.
    // Only the page saying it is done plays on: when nobody answered and the time limit ended the break, nobody is there to watch it start.
    if (wasPlaying.current && how === 'done') void video.play().then(() => ended(true), () => ended(false))
    else ended(false)
  }, [ref])
  const left = Math.max(0, seconds - played)
  useKeepPointer(due || (!!url && left <= NOTICE))
  return { due, left, start, end }
}

/** Keeps everything on the page but `el` inert (the siblings of it and of each of its parents), so the keyboard cannot reach what a
 *  full-screen break covers. Kept, not set once: the pause that starts a break brings the cinema bars back (React takes their `inert`
 *  off), and the player can add a warning with buttons while the break is up. Returns the undoing. */
export function inertAround(el: HTMLElement): () => void {
  const made = new Set<Element>()
  const mark = () => {
    if (!el.isConnected) return                                      // the break ending: its removal is seen before the undoing
    for (let at: HTMLElement | null = el; at && at !== document.body; at = at.parentElement) {
      for (const other of at.parentElement!.children) {
        if (other !== at && !other.hasAttribute('inert')) { other.setAttribute('inert', ''); made.add(other) }
      }
    }
  }
  mark()
  const watch = new MutationObserver(mark)
  watch.observe(document.body, { subtree: true, childList: true, attributeFilter: ['inert'] })
  return () => { watch.disconnect(); made.forEach(m => m.removeAttribute('inert')) }
}

/** The break's page, filling the picture, until it says it is done or `limitMinutes` pass. */
export function BreakFrame({ url, limitMinutes, onDone }: { url: string; limitMinutes: number; onDone: (how: 'done' | 'limit') => void }) {
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const timer = setTimeout(() => onDone('limit'), limitMinutes * 60_000)     // first: nothing below can stop the break ending
    const origin = pageOrigin(url)
    const onMessage = (e: MessageEvent) => { if (isDone(e, frame.current?.contentWindow, origin)) onDone('done') }
    window.addEventListener('message', onMessage)
    return () => { window.removeEventListener('message', onMessage); clearTimeout(timer) }
  }, [url, limitMinutes, onDone])
  const full = useAppFull()
  const cover = useRef<HTMLDivElement>(null)
  useEffect(() => { if (full) return inertAround(cover.current!) }, [full])
  // The focus goes back where it was, so the player's keys work after the break. After the effect above, whose undoing must come first:
  // nothing inert can be focused.
  const [before] = useState(() => document.activeElement)
  useEffect(() => {
    const player = cover.current!.closest('[role="group"]')
    return () => {
      if (document.activeElement && document.activeElement !== document.body) return
      // Break now goes as the break starts, so there is no going back to it: the player's first control, then.
      const to = before?.isConnected && before !== document.body ? before : player?.querySelector('button:not(:disabled)')
      if (to instanceof HTMLElement) to.focus({ preventScroll: true })
    }
  }, [before])
  // Not from under someone typing (a search, in a window): the page beside the break can still be used there.
  const takeFocus = () => { if (!document.activeElement?.matches('input, textarea')) frame.current!.focus({ preventScroll: true }) }
  return (
    <div ref={cover} className="tube-break absolute inset-0">
      <iframe ref={frame} src={url} title="Break" onLoad={takeFocus} allow="autoplay; fullscreen" className="size-full border-0 bg-tube-screen" />
      {full && (
        <button type="button" onClick={() => setAppFull(false)} aria-label="Leave full screen" title="Leave full screen" className="absolute top-3 right-3 grid size-10 place-items-center rounded-full bg-tube-badge text-tube-on-screen">
          <Minimize className="size-5" strokeWidth={1.75} />
        </button>
      )}
    </div>
  )
}
