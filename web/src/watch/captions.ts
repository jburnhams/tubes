// Subtitles on the Watch page: the server asks the video's source for them the first time it is watched (src/tubes/subtitles.py), so
// they can arrive a little after the video has started; the player takes them whenever they do. Whether captions are on is one choice for
// this browser, kept across videos.
import { useCallback, useMemo, useState } from 'react'
import { type MediaTextTrack, useLoad } from 'strata-react'
import { api, keys, paths, withBase } from '../api'

export const CAPTIONS_KEY = 'tubes.captions'
export const CAPTIONS_POLL_MS = 3000

const readOn = (): boolean => {
  try { return localStorage.getItem(CAPTIONS_KEY) === 'on' } catch { return false }
}

/** What `MediaPlayer` is given for a video's captions. A failed read only means no Captions button. */
export function useCaptions(id: string): { tracks: MediaTextTrack[]; defaultCaptions: boolean; onCaptionsChange: (on: boolean) => void } {
  const load = useLoad({ queryKey: keys.subtitles(id), queryFn: () => api.subtitles(id), refetchInterval: q => (q.state.data?.state === 'fetching' ? CAPTIONS_POLL_MS : false) })
  const found = load.status === 'ready' ? load.data.tracks : undefined
  const tracks = useMemo(() => (found ?? []).map(t => ({ src: withBase(paths.subtitle(id, t.file)), srclang: t.language, label: t.label })), [found, id])
  const [defaultCaptions] = useState(readOn)
  const onCaptionsChange = useCallback((on: boolean) => {
    try { localStorage.setItem(CAPTIONS_KEY, on ? 'on' : 'off') } catch { /* private browsing: kept for this player only */ }
  }, [])
  return { tracks, defaultCaptions, onCaptionsChange }
}
