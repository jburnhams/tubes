// The one question: "Which videos have these words in their title?" The words are in the URL (?q=), so a search can be linked and
// reloaded. Results are wide rows, a page at a time, in Recommended order (the closest titles that are also likely to appeal first) unless a strict order is chosen; the filters above them (FilterBar)
// narrow by channel and group, and by source, length, upload date, kind, language, watched state, captions, quality and
// "saved here" under More filters. All of them are in the URL too, and a new search keeps them.
import { useSearchParams } from 'react-router'
import { DataView, FilterBar, chosenFilters, useLoad, type FilterSelect, type FilterSwitch } from 'strata-react'
import { api, keys, type VideoFilter, type When } from '../api'
import { More, RowsSkeleton, VideoRow, useChannelsById } from './cards'
import { FromHere } from './from'
import { Nothing, trouble } from './Shown'
import { Meant } from './Meant'
import { useVideos } from './useVideos'

export const FILTER_PARAMS = ['channel', 'group', 'sort', 'source', 'length', 'when', 'kind', 'language', 'watched', 'captions', 'hd', 'saved']

const opts = (...pairs: [string, string][]) => pairs.map(([value, label]) => ({ value, label }))
const SORT = opts(['new', 'Newest first'], ['old', 'Oldest first'], ['views', 'Most viewed'], ['longest', 'Longest'], ['shortest', 'Shortest'])   // Recommended is the unsorted default (src/tubes/recommended.py); each of these is a strict order
export const SOURCE = opts(['youtube', 'YouTube'], ['iplayer', 'iPlayer'], ['plex', 'Plex'])
const LENGTH = opts(['short', 'Under 4 minutes'], ['medium', '4 to 20 minutes'], ['long', 'Over 20 minutes'])
const WHEN = opts(['day', 'Today'], ['week', 'This week'], ['month', 'This month'], ['year', 'This year'])
const KIND = opts(['video', 'Videos'], ['episode', 'Episodes'], ['film', 'Films'])
const WATCHED = opts(['unseen', 'Not watched to the end'], ['seen', 'Watched to the end'])
const SWITCHES: FilterSwitch[] = [{ param: 'captions', label: 'Captions only' }, { param: 'hd', label: 'HD only (720p and up)' }, { param: 'saved', label: 'Saved here only' }]

/** A language's name in the viewer's own language, from its base code (`fr` → "French"). */
export const languageName = (code: string) => { try { return new Intl.DisplayNames(undefined, { type: 'language' }).of(code)! } catch { return code } }   // `of` answers a string for any well-formed code

/** The selects of the search page; a channel's or group's own page leaves out the one it is already narrowed by (and a channel's the source). */
export function useFields(leave: string[] = []): FilterSelect[] {
  const channels = useLoad({ queryKey: keys.channels, queryFn: api.channels })
  const groups = useLoad({ queryKey: keys.groups, queryFn: api.groups })
  const shown = useLoad({ queryKey: keys.shown, queryFn: api.shown })
  const channelChoices = channels.status === 'ready' ? channels.data.filter(c => c.videos > 0).map(c => ({ value: c.id, label: c.title })) : []
  const groupChoices = groups.status === 'ready' ? groups.data.map(g => ({ value: String(g.id), label: g.name })) : []
  const languages = shown.status === 'ready' ? shown.data.language_counts.filter(l => l.code).map(l => ({ value: l.code!, label: languageName(l.code!) })) : []
  const all: FilterSelect[] = [
    { param: 'channel', label: 'Channel', any: 'Any channel', options: channelChoices },
    { param: 'group', label: 'Group', any: 'Any group', options: groupChoices },
    { param: 'sort', label: 'Order', any: 'Recommended', options: SORT },
    { param: 'source', label: 'Source', any: 'Any source', options: SOURCE, more: true },
    { param: 'length', label: 'Length', any: 'Any length', options: LENGTH, more: true },
    { param: 'when', label: 'Uploaded', any: 'Any time', options: WHEN, more: true },
    { param: 'kind', label: 'Kind', any: 'Any kind', options: KIND, more: true },
    { param: 'language', label: 'Language', any: 'Any language', options: languages, more: true },
    { param: 'watched', label: 'Watched', any: 'Watched or not', options: WATCHED, more: true },
  ]
  return all.filter(f => !leave.includes(f.param))
}

export { SWITCHES }

/** The narrowings the URL holds, as a video filter (the search page's, and a channel's or group's page's). */
export function narrowOf(c: Record<string, string>): VideoFilter {
  return { channel: c.channel, group: c.group, sort: c.sort, source: c.source, length: c.length, when: c.when as When | undefined, kind: c.kind, language: c.language, watched: c.watched, captions: !!c.captions, hd: !!c.hd, saved: !!c.saved }
}

function Results({ q, narrow }: { q: string; narrow: VideoFilter }) {
  const list = useVideos({ q, ...narrow })
  const byId = useChannelsById()
  return (
    <>
    <Meant filter={{ q, ...narrow }} />
    <DataView error={trouble} state={list} skeleton={<RowsSkeleton />} isEmpty={vs => vs.length === 0} empty={<Nothing title="No titles match">Try fewer words, a different spelling, or loosen the filters. Words can be in any order.</Nothing>}>
      {vs => (
        <>
          <ul aria-label={`Videos matching “${q}”`} className="grid gap-4">{vs.map((v, i) => <VideoRow key={v.id} v={v} channel={byId.get(v.channel_id)} rank={i} />)}</ul>
          <More list={list} skeleton={<RowsSkeleton rows={2} />} />
        </>
      )}
    </DataView>
    </>
  )
}

export function SearchScreen() {
  const [params] = useSearchParams()
  const q = (params.get('q') ?? '').trim()
  const fields = useFields()
  const c = chosenFilters(params, fields, SWITCHES)
  // A choice the lists have not loaded yet is held back, so the first read is not for a channel it cannot name: an unknown one is dropped by `chosenFilters`.
  const narrow = narrowOf(c)
  return (
    <div className="mx-auto max-w-5xl">
      <h1 className="sr-only">{q ? `Search: ${q}` : 'Search'}</h1>
      {q ? (
        <>
          <FilterBar label="Narrow the results" fields={fields} switches={SWITCHES} />
          <FromHere source="search" detail={q}><Results key={`${q}|${JSON.stringify(narrow)}`} q={q} narrow={narrow} /></FromHere>
        </>
      ) : <Nothing title="Search the titles">Type a word or two from a title in the box at the top. Every word has to appear, in any order.</Nothing>}
    </div>
  )
}
