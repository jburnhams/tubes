// The one question: "What is there to watch?" As on the old Tubes home: a row of chips (all, then
// each channel) over a grid of the library in Recommended order (what is likely to appeal: src/tubes/recommended.py), read a page at a
// time as the page scrolls. Before the library has any videos, it says where to add a channel.
// Above the grid, two rows. Still watching: the videos part watched lately (src/tubes/viewing.py), the last played first, each with how far
// it got; a play from there picks up where it stopped. Similar to last watched: videos near the last ten watched by their embeddings, mixed
// with how recommended each is (src/tubes/upnext.py). A row with none is not there at all.
import { Link } from 'react-router'
import { DataView, useLoad } from 'strata-react'
import { api, keys } from '../api'
import { GridSkeleton, More, VideoCard, VideoGrid, useChannelsById } from './cards'
import { FromHere, fromState } from './from'
import { Nothing, trouble } from './Shown'
import { useVideos } from './useVideos'

function Chips() {
  const channels = useLoad({ queryKey: keys.channels, queryFn: api.channels })
  const chip = 'shrink-0 rounded-tube-sm px-3 py-1.5 text-tube-sm font-medium'
  return (
    <nav aria-label="Channels" className="relative -mt-2 mb-6 flex gap-3 overflow-x-auto pb-1">
      <span aria-current="page" className={`${chip} bg-tube-ink text-tube-page`}>All</span>
      {channels.status === 'ready' && channels.data.map((c, i) => <Link key={c.id} to={`/channels/${encodeURIComponent(c.id)}`} state={fromState({ source: 'chips' }, i)} className={`${chip} bg-tube-chip text-tube-ink hover:bg-tube-chip-hover`}>{c.title}</Link>)}
    </nav>
  )
}

/** How many videos the Similar to last watched row offers. */
export const HOME_SIMILAR = 12

/** Videos like the last ten watched, as a row that scrolls sideways like Still watching. Each list it draws is one decision in the shared log
 *  (the server records it as it answers), and a play from it is kept as `similar` with its place in the row. With none (nothing watched yet,
 *  or not yet embedded), or if the read fails, the row is not there: the page below is the same either way. */
export function SimilarToLast() {
  const load = useLoad({ queryKey: keys.similarToLast, queryFn: () => api.similarToLast(HOME_SIMILAR) })
  const byId = useChannelsById()
  const vs = load.status === 'ready' ? load.data : []                   // loading, a failed read and no picks all leave the row out
  if (vs.length === 0) return null
  return (
    <section aria-labelledby="home-similar" className="mb-10 grid gap-4">
      <h2 id="home-similar" className="text-tube-lg font-bold">Similar to last watched</h2>
      <FromHere source="similar">
        <ul aria-label="Similar to last watched" className="relative flex gap-4 overflow-x-auto pb-2">
          {vs.map((v, i) => <VideoCard key={v.id} v={v} channel={byId.get(v.channel_id)} rank={i} className="w-72 shrink-0" />)}
        </ul>
      </FromHere>
    </section>
  )
}

/** The part-watched videos as one row that scrolls sideways, so it never pushes the newest far down. The row is `relative`
 *  so anything absolutely placed in it is clipped by its scroll box, not laid out against the page (which then scrolls sideways). */
export function ContinueWatching() {
  const load = useLoad({ queryKey: keys.continueWatching, queryFn: () => api.continueWatching() })
  const byId = useChannelsById()
  return (
    <DataView error={trouble} state={load} skeleton={null} isEmpty={vs => vs.length === 0} empty={null}>
      {vs => (
        <section aria-labelledby="continue" className="mb-10 grid gap-4">
          <h2 id="continue" className="text-tube-lg font-bold">Still watching</h2>
          <FromHere source="continue">
            <ul aria-label="Still watching" className="relative flex gap-4 overflow-x-auto pb-2">
              {vs.map((v, i) => <VideoCard key={v.id} v={v} channel={byId.get(v.channel_id)} rank={i} className="w-72 shrink-0" />)}
            </ul>
          </FromHere>
        </section>
      )}
    </DataView>
  )
}

export function HomeScreen() {
  const list = useVideos({})
  return (
    <>
      <h1 className="sr-only">Home</h1>
      <Chips />
      <ContinueWatching />
      <SimilarToLast />
      <FromHere source="home">
        <DataView error={trouble}
          state={list}
          skeleton={<GridSkeleton />}
          isEmpty={vs => vs.length === 0}
          empty={<Nothing title="No videos yet">Videos appear here once a channel is in the library. <Link to="/admin/library" className="text-tube-focus">Add one in Admin</Link>.</Nothing>}
        >
          {vs => <><VideoGrid videos={vs} label="Recommended videos" /><More list={list} skeleton={<GridSkeleton cards={4} />} /></>}
        </DataView>
      </FromHere>
    </>
  )
}
