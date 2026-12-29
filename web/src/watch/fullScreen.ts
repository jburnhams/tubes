// Full screen for the whole app, not for the player: the document element is what goes full screen, so changing page (Up next, the
// grid at a video's end, a search) stays full screen, where an element's full screen ends when the element is replaced. The top bar's
// button and the player's own (strata-react's MediaPlayer `fullscreen`) are the same switch. On the Watch page it is a cinema: the
// player fills the screen and the bars around it (top bar, rail, Up next, details) slide away while it plays and the person is still,
// and come back when the pointer moves, a key is pressed or the video stops (tube.css draws it from the shell's data attributes).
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

/** How long the person is still, with a video playing, before the bars go. */
export const AWAY_MS = 3000

/** Whether the bars are away: `on`, a video is playing, and nothing has moved for `AWAY_MS`. The pointer resting on a bar (`[data-bar]`)
 *  keeps them, so a description can be read. Playing is heard from the media events, which do not bubble, so they are captured. */
export function useAway(on: boolean): boolean {
  const [away, setAway] = useState(false)
  useEffect(() => {
    if (!on) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let onBar = false
    const playing = () => [...document.querySelectorAll('video')].some(v => !v.paused && !v.ended)
    const wake = () => {
      clearTimeout(timer)
      setAway(false)
      if (!onBar && playing()) timer = setTimeout(() => setAway(true), AWAY_MS)
    }
    const move = (e: Event) => {
      onBar = e.target instanceof Element && !!e.target.closest('[data-bar]')
      wake()
    }
    const moves = ['pointermove', 'pointerdown'], others = ['keydown', 'wheel', 'play', 'pause', 'ended', 'emptied']
    moves.forEach(t => document.addEventListener(t, move, true))
    others.forEach(t => document.addEventListener(t, wake, true))
    wake()
    return () => {
      clearTimeout(timer)
      setAway(false)
      moves.forEach(t => document.removeEventListener(t, move, true))
      others.forEach(t => document.removeEventListener(t, wake, true))
    }
  }, [on])
  return on && away
}
