// What a list page gives for finding a video or a channel: a words box held in the URL (?q=), and the same filters and order the
// search page has. A channel's or group's page narrows its videos on the server (as Search does); the Channels and Groups pages
// hold every row already, so they narrow and order them here.
import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { FilterBar, chosenFilters, type FilterSelect } from 'strata-react'
import { SOURCE, SWITCHES, narrowOf, useFields } from './SearchScreen'
import type { VideoFilter } from '../api'

/** A box for words, kept in the URL as `?q=` a moment after typing stops (so the list is not asked for at every key). */
export function QueryBox({ label, placeholder }: { label: string; placeholder: string }) {
  const [params, setParams] = useSearchParams()
  const url = params.get('q') ?? ''
  const [text, setText] = useState(url)
  useEffect(() => setText(url), [url])
  useEffect(() => {
    if (text.trim() === url.trim()) return
    const t = setTimeout(() => setParams(p => { const n = new URLSearchParams(p); if (text.trim()) n.set('q', text.trim()); else n.delete('q'); return n }, { replace: true }), 300)
    return () => clearTimeout(t)
  }, [text, url, setParams])
  return (
    <div className="relative max-w-md flex-1">
      <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-tube-quiet" strokeWidth={1.75} />
      <input type="search" value={text} onChange={e => setText(e.target.value)} placeholder={placeholder} aria-label={label} autoComplete="off"
        className="h-10 w-full rounded-full border border-tube-field-line bg-tube-field pl-9 pr-4 text-tube-sm text-tube-ink placeholder:text-tube-quiet focus:border-tube-focus focus:outline-none" />
    </div>
  )
}

/** The words box and filters over a channel's or group's videos, and the filter they make (to add to the page's own `channel` or `group`). */
export function useVideoNarrow({ leave }: { leave: string[] }): { bar: React.JSX.Element; narrow: VideoFilter } {
  const [params] = useSearchParams()
  const fields = useFields(['channel', 'group', ...leave])
  const narrow = { ...narrowOf(chosenFilters(params, fields, SWITCHES)), q: params.get('q') ?? undefined }
  return {
    narrow,
    bar: (
      <div className="mb-6 grid gap-2">
        <QueryBox label="Search these videos" placeholder="Search these videos" />
        <FilterBar label="Narrow the videos" fields={fields} switches={SWITCHES} />
      </div>
    ),
  }
}

/** The words, the choices and the order for a page of rows held whole: `{q, chosen}` from the URL and the bar to draw. */
export function useRowsNarrow({ fields, label, placeholder }: { fields: FilterSelect[]; label: string; placeholder: string }) {
  const [params] = useSearchParams()
  const chosen = chosenFilters(params, fields)
  return {
    q: (params.get('q') ?? '').trim().toLowerCase(),
    chosen,
    bar: (
      <div className="mb-6 grid gap-2">
        <QueryBox label={label} placeholder={placeholder} />
        <FilterBar label={label} fields={fields} />
      </div>
    ),
  }
}

/** The selects of the Channels page: where a channel comes from, and the order. */
export const CHANNEL_FIELDS: FilterSelect[] = [
  { param: 'source', label: 'Source', any: 'Any source', options: SOURCE },
  { param: 'sort', label: 'Order', any: 'Library order', options: [{ value: 'name', label: 'Name A to Z' }, { value: 'videos', label: 'Most videos' }, { value: 'fewest', label: 'Fewest videos' }, { value: 'latest', label: 'Latest upload' }] },
]

const same = (a: string | null | undefined, q: string) => (a ?? '').toLowerCase().includes(q)

/** The channels whose name or handle has every word, from the source asked for, in the order chosen. */
export function narrowChannels<C extends { title: string; handle: string | null; platform: string; videos: number; latest: string | null }>(cs: C[], q: string, chosen: Record<string, string>): C[] {
  const words = q.split(/\s+/).filter(Boolean)
  const out = cs.filter(c => (!chosen.source || c.platform === chosen.source) && words.every(w => same(c.title, w) || same(c.handle, w)))
  if (chosen.sort === 'name') out.sort((a, b) => a.title.localeCompare(b.title))
  else if (chosen.sort === 'videos') out.sort((a, b) => b.videos - a.videos)
  else if (chosen.sort === 'fewest') out.sort((a, b) => a.videos - b.videos)
  else if (chosen.sort === 'latest') out.sort((a, b) => (b.latest ?? '').localeCompare(a.latest ?? ''))
  return out
}

/** The selects of the Groups page: what a group is of (where any say), and the order. */
export const groupFields = (kinds: string[]): FilterSelect[] => [
  ...(kinds.length ? [{ param: 'kind', label: 'Kind', any: 'Any kind', options: kinds.map(k => ({ value: k, label: k })) }] : []),
  { param: 'sort', label: 'Order', any: 'Largest first', options: [{ value: 'small', label: 'Smallest first' }, { value: 'name', label: 'Name A to Z' }] },
]

/** The groups whose name has every word, of the kind asked for, in the order chosen (the server's, largest first, unless A to Z). */
export function narrowGroups<G extends { name: string; kind: string | null; videos: number }>(gs: G[], q: string, chosen: Record<string, string>): G[] {
  const words = q.split(/\s+/).filter(Boolean)
  const out = gs.filter(g => (!chosen.kind || g.kind === chosen.kind) && words.every(w => same(g.name, w)))
  if (chosen.sort === 'name') out.sort((a, b) => a.name.localeCompare(b.name))
  else if (chosen.sort === 'small') out.sort((a, b) => a.videos - b.videos)
  return out
}

/** The tag values whose name has every word, ordered by most videos (the server's), fewest or A to Z. */
export function narrowTagValues<V extends { name: string; items: number }>(vs: V[], q: string, chosen: Record<string, string>): V[] {
  const words = q.split(/\s+/).filter(Boolean)
  const out = vs.filter(v => words.every(w => same(v.name, w)))
  if (chosen.sort === 'name') out.sort((a, b) => a.name.localeCompare(b.name))
  else if (chosen.sort === 'small') out.sort((a, b) => a.items - b.items)
  return out
}
