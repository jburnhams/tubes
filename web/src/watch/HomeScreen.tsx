// The one question: "What is there to watch?" As on the old Tubes home: a row of chips (all, then
// each channel) over a grid of the newest videos in the library, read a page at a time as the page
// scrolls. Before the library has any videos, it says where to add a channel.
// Above the grid, Up next (the recommender's picks) and Continue watching: the videos part watched lately (src/tubes/viewing.py), the last
// played first, each with how far it got; a play from there picks up where it stopped. With none,
// the row is not there at all.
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

/** How many videos the row offers. */
export const HOME_UP_NEXT = 12

/** The recommender's picks as the page's first row, scrolling sideways like Continue watching. Each list it draws is one decision in the
 *  shared log (the server records it as it answers), and a play from it is kept as `up_next` with its place in the row. With none, or if
 *  the read fails, the row is not there: the page below is the same either way. */
export function UpNext() {
  const load = useLoad({ queryKey: keys.shuffle, queryFn: () => api.shuffle(HOME_UP_NEXT) })
  const byId = useChannelsById()
  return (
    <DataView error={() => null} state={load} skeleton={null} isEmpty={vs => vs.length === 0} empty={null}>
      {vs => (
        <section aria-labelledby="home-up-next" className="mb-10 grid gap-4">
          <h2 id="home-up-next" className="text-tube-lg font-bold">Up next</h2>
          <FromHere source="up_next">
            <ul aria-label="Up next" className="relative flex gap-4 overflow-x-auto pb-2">
              {vs.map((v, i) => <VideoCard key={v.id} v={v} channel={byId.get(v.channel_id)} rank={i} className="w-72 shrink-0" />)}
            </ul>
          </FromHere>
        </section>
      )}
    </DataView>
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
          <h2 id="continue" className="text-tube-lg font-bold">Continue watching</h2>
          <FromHere source="continue">
            <ul aria-label="Continue watching" className="relative flex gap-4 overflow-x-auto pb-2">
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
      <UpNext />
      <ContinueWatching />
      <FromHere source="home">
        <DataView error={trouble}
          state={list}
          skeleton={<GridSkeleton />}
          isEmpty={vs => vs.length === 0}
          empty={<Nothing title="No videos yet">Videos appear here once a channel is in the library. <Link to="/admin/library" className="text-tube-focus">Add one in Admin</Link>.</Nothing>}
        >
          {vs => <><VideoGrid videos={vs} label="Newest videos" /><More list={list} skeleton={<GridSkeleton cards={4} />} /></>}
        </DataView>
      </FromHere>
    </>
  )
}
