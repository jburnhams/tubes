// A searchable, filterable, sortable list of videos, one component for every page that lists a set of them: a channel's, a group's and a
// tag's (Search is the same list with its words in the top bar). The page says which videos it is of (`scope`: a channel, a group or a
// tag), which filters it leaves out because the page already narrows by them (`leave`), what to call the list, and how to draw the
// page it has (a grid, or an iPlayer programme's episodes by series); the words box, the filters and their order, the paging, the
// states and More are here, so the pages cannot drift apart. The choices are in the URL, so a narrowed list can be linked and reloaded.
import type { ReactNode } from 'react'
import { DataView } from 'strata-react'
import type { Video, VideoFilter } from '../api'
import { GridSkeleton, More, VideoGrid } from './cards'
import { useVideoNarrow } from './Narrow'
import { Nothing, trouble } from './Shown'
import { Meant } from './Meant'
import { useVideos } from './useVideos'

export function VideoList({ scope, leave = [], label, showChannel = true, empty, draw }: {
  /** What the list is of: `{channel}`, `{group}` or `{tag}` (as `VideoFilter`). */
  scope: Pick<VideoFilter, 'channel' | 'group' | 'tag'>
  /** Filters the page already narrows by (`source` on a channel's page). */
  leave?: string[]
  /** The list's name for assistive technology: `Videos in Dinosaurs`. */
  label: string
  /** Whether each video names its channel (not on a channel's own page). */
  showChannel?: boolean
  /** What to say when nothing is there: a title and a sentence. */
  empty: { title: string; text: string }
  /** Draws the videos read so far, in place of the grid (an iPlayer programme's episodes under their series). */
  draw?: (videos: Video[]) => ReactNode
}) {
  const { bar, narrow } = useVideoNarrow({ leave })
  const list = useVideos({ ...narrow, ...scope })
  return (
    <>
      {bar}
      <Meant filter={{ ...narrow, ...scope }} />
      <DataView error={trouble} state={list} skeleton={<GridSkeleton cards={8} />} isEmpty={vs => vs.length === 0}
        empty={<Nothing title={narrow.q || Object.values(narrow).some(Boolean) ? 'No videos match' : empty.title}>{narrow.q || Object.values(narrow).some(Boolean) ? 'Try fewer words, or loosen the filters.' : empty.text}</Nothing>}>
        {vs => <>{draw ? draw(vs) : <VideoGrid videos={vs} label={label} showChannel={showChannel} />}<More list={list} skeleton={<GridSkeleton cards={4} />} /></>}
      </DataView>
    </>
  )
}
