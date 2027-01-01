// Full screen for the whole app, not for the player: the document element is what goes full screen, so changing page (Up next, the
// grid at a video's end, a search) stays full screen, where an element's full screen ends when the element is replaced. The top bar's
// button and the player's own (strata-react's MediaPlayer `fullscreen`) are the same switch. On the Watch page it is a cinema: the
// player fills the screen and the bars around it (top bar, rail, Up next, details) slide away while it plays and the person is still,
// and come back when the pointer moves over the window, a key is pressed or the video stops (tube.css draws it from the shell's data attributes).
import { useEffect, useState, useSyncExternalStore } from 'react'

export const canAppFull = () => document.fullscreenEnabled === true && typeof document.documentElement.requestFullscreen === 'function'

const subscribe = (changed: () => void) => {
  document.addEventListener('fullscreenchange', changed)
  return () => document.removeEventListener('fullscreenchange', changed)
}
const isFull = () => !!document.fullscreenElement && document.fullscreenElement === document.documentElement

export const useAppFull = () => useSyncExternalStore(subscribe, isFull)

/** A refusal (no recent click or key) leaves the page as it is. */
export function setAppFull(on: boolean): void {
  if (on === isFull()) return
  void (on ? document.documentElement.requestFullscreen() : document.exitFullscreen()).catch(() => undefined)
}

// Whether this window has the focus (a frame inside it, such as a break's page, counts). A browser may not redraw the pointer for a
// window without it, so one hidden there can stay hidden until a click, over whatever has since appeared under it.
const focusChanges = (changed: () => void) => {
  addEventListener('focus', changed)
  addEventListener('blur', changed)
  return () => { removeEventListener('focus', changed); removeEventListener('blur', changed) }
}
export const useWindowFocused = () => useSyncExternalStore(focusChanges, () => document.hasFocus())

// What needs the pointer on screen though nothing has moved: a break about to come, or one that is up. Hiding stops before the break
// rather than with it, so that its page never depends on the browser drawing the pointer again at that moment.
let pointerKept = 0
const keptChanges = new Set<() => void>()
const keep = (by: 1 | -1) => { pointerKept += by; keptChanges.forEach(changed => changed()) }
const onKept = (changed: () => void) => { keptChanges.add(changed); return () => { keptChanges.delete(changed) } }

/** Keeps the pointer from being hidden while `on`. */
export function useKeepPointer(on: boolean): void {
  useEffect(() => {
    if (!on) return
    keep(1)
    return () => keep(-1)
  }, [on])
}
export const usePointerKept = () => useSyncExternalStore(onKept, () => pointerKept > 0)

/** How long the person is still, with a video playing, before the bars go. */
export const AWAY_MS = 3000

/** Whether the bars are away: `on`, a video is playing, and nothing has moved for `AWAY_MS`, or at once when the mouse leaves
 *  the window (for another screen: the bars come back only with the mouse over it). The pointer resting on a bar (`[data-bar]`) keeps them, so a description can be read. Playing is heard from the media events, which do not bubble, so they are captured. */
export function useAway(on: boolean): boolean {
  const [away, setAway] = useState(false)
  useEffect(() => {
    if (!on) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let onBar = false
    let outside = false
    const playing = () => [...document.querySelectorAll('video')].some(v => !v.paused && !v.ended)
    const wake = (hidden: boolean) => {
      clearTimeout(timer)
      setAway(hidden && playing())
      if (!onBar && playing()) timer = setTimeout(() => setAway(true), AWAY_MS)
    }
    const move = (e: Event) => {
      outside = false
      onBar = e.target instanceof Element && !!e.target.closest('[data-bar]')
      wake(false)
    }
    // While the mouse is elsewhere, the next video starting (or one resuming after a break) brings nothing back.
    const media = () => wake(outside)
    // A key is someone here, wherever the mouse is: the bars show for a while, and the mouse is still where it was.
    const key = () => wake(false)
    // Only a mouse: a lifted finger also "leaves" with nothing under it. Leaving by way of a bar must not count as resting on it.
    const leave = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse' || e.relatedTarget) return
      outside = true
      onBar = false
      media()
    }
    const moves = ['pointermove', 'pointerdown', 'wheel'], others = ['play', 'pause', 'ended', 'emptied']
    moves.forEach(t => document.addEventListener(t, move, true))
    others.forEach(t => document.addEventListener(t, media, true))
    document.addEventListener('keydown', key, true)
    document.addEventListener('pointerout', leave, true)
    media()
    return () => {
      clearTimeout(timer)
      setAway(false)
      moves.forEach(t => document.removeEventListener(t, move, true))
      others.forEach(t => document.removeEventListener(t, media, true))
      document.removeEventListener('keydown', key, true)
      document.removeEventListener('pointerout', leave, true)
    }
  }, [on])
  return on && away
}
