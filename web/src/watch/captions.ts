// Subtitles on the Watch page: the server asks the video's source for them the first time it is watched (src/tubes/subtitles.py), so
// they can arrive a little after the video has started; the player takes them whenever they do. Whether captions are on is one choice for
// this browser, kept across videos.
import { useCallback, useMemo, useState } from 'react'
import { type MediaTextTrack, useLoad } from 'strata-react'
import { api, keys, paths, withBase } from '../api'

export const CAPTIONS_KEY = 'tubes.captions'
export const CAPTIONS_POLL_MS = 3000

/** On or off, and the track last chosen by its label (the player takes the first when a video has none of that name). */
type Choice = { on: boolean; label?: string }

const read = (): Choice => {
  try {
    const kept = JSON.parse(localStorage.getItem(CAPTIONS_KEY) ?? '{}') as Partial<Choice>
    return { on: kept.on === true, label: typeof kept.label === 'string' ? kept.label : undefined }
  } catch { return { on: false } }
}

/** What `MediaPlayer` is given for a video's captions. A failed read only means no Captions button. */
export function useCaptions(id: string): { tracks: MediaTextTrack[]; defaultCaptions: boolean; preferredCaptions?: string; onCaptionsChange: (on: boolean, track: MediaTextTrack) => void } {
  const load = useLoad({ queryKey: keys.subtitles(id), queryFn: () => api.subtitles(id), refetchInterval: q => (q.state.data?.state === 'fetching' ? CAPTIONS_POLL_MS : false) })
  const found = load.status === 'ready' ? load.data.tracks : undefined
  const tracks = useMemo(() => (found ?? []).map(t => ({ src: withBase(paths.subtitle(id, t.file)), srclang: t.language, label: t.label })), [found, id])
  const [kept] = useState(read)
  const onCaptionsChange = useCallback((on: boolean, track: MediaTextTrack) => {
    try { localStorage.setItem(CAPTIONS_KEY, JSON.stringify({ on, label: track.label } satisfies Choice)) } catch { /* private browsing: kept for this player only */ }
  }, [])
  return { tracks, defaultCaptions: kept.on, preferredCaptions: kept.label, onCaptionsChange }
}
