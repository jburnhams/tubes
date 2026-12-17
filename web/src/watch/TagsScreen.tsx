// The one question for the three tag pages: "What is there under this tag?" Tags are curated (a short list of types a person keeps, each
// with a colour) and free-form inside a type (values folded to one tag). /tags lists the types; /tags/:type is the Channels page for a
// type's values, each a picture of one of its videos (picked anew on each read, as Groups does) with its name and how many videos it
// holds, narrowed by words and ordered by name or size; /tags/:type/:key is a value's videos in the common list (VideoList), with its
// colour as the lozenge by the heading. An item can have many values, so one video appears under every tag it has.
import { Link, useParams } from 'react-router'
import { DataView, HttpError, Thumbnail, TagLozenge, describeHttpError, useLoad, type FilterSelect } from 'strata-react'
import { api, keys, type TagValue } from '../api'
import { Counted, gridClass } from './cards'
import { videoCount } from './format'
import { fallbackThumbnail, isPlaceholder, reportMissing } from './missing'
import { narrowTagValues, useRowsNarrow } from './Narrow'
import { Nothing, trouble } from './Shown'
import { VideoList } from './VideoList'

export const tagPath = (type: string, key?: string) => `/tags/${encodeURIComponent(type)}${key === undefined ? '' : `/${encodeURIComponent(key)}`}`

/** The Tags page: the types, each a link to its values. */
export function TagsScreen() {
  const load = useLoad({ queryKey: keys.tagTypes, queryFn: api.tagTypes })
  return (
    <>
      <h1 className="mb-6 text-tube-lg font-bold">Tags</h1>
      <DataView error={trouble} state={load} isEmpty={ts => ts.length === 0}
        skeleton={<div aria-hidden className="flex flex-wrap gap-3">{Array.from({ length: 5 }, (_, i) => <div key={i} className="h-8 w-28 rounded-pill bg-tube-chip motion-safe:animate-pulse" />)}</div>}
        empty={<Nothing title="No tags yet">A person adds tag types with tubes tag type, then tags videos and channels, and they appear here.</Nothing>}>
        {ts => (
          <ul aria-label="Tag types" className="flex flex-wrap gap-3">
            {ts.map(t => <li key={t.type}><TagLozenge name={`${t.name} · ${t.values}`} slot={t.colour} to={tagPath(t.type)} /></li>)}
          </ul>
        )}
      </DataView>
    </>
  )
}

const ORDER: FilterSelect[] = [{ param: 'sort', label: 'Order', any: 'Most videos', options: [{ value: 'small', label: 'Fewest videos' }, { value: 'name', label: 'Name A to Z' }] }]

/** A tag value's picture: one of its videos' thumbnail, or plain grey when none has one. */
function ValuePicture({ v }: { v: TagValue }) {
  const src = v.thumbnail ? [v.thumbnail, fallbackThumbnail(v.thumbnail)].filter((s): s is string => !!s) : null
  return (
    <Thumbnail src={src} alt="" aspect="16/9" eager className="block rounded-tube" fallback={<span className="block size-full bg-tube-chip" />}
      onLoad={img => !isPlaceholder(img)} onMissing={() => reportMissing(v.thumbnail_item!)} />
  )
}

/** One type: its values as a grid of pictures, with a words box and an order. */
export function TagTypeScreen() {
  const { type = '' } = useParams()
  const types = useLoad({ queryKey: keys.tagTypes, queryFn: api.tagTypes })
  const load = useLoad({
    queryKey: keys.tagValues(type), queryFn: () => api.tagValues(type), staleTime: Infinity, gcTime: 0,
    describeError: e => (e instanceof HttpError && e.status === 404 ? 'There is no such tag type. It may have been removed since the link was made.' : describeHttpError(e)),
  })
  const name = types.status === 'ready' ? types.data.find(t => t.type === type)?.name : undefined
  const { q, chosen, bar } = useRowsNarrow({ fields: ORDER, label: 'Narrow the tags', placeholder: `Search ${name ?? 'tags'}` })
  return (
    <>
      <h1 className="mb-6 text-tube-lg font-bold">{name ?? 'Tags'}</h1>
      {bar}
      <DataView error={trouble} state={load} isEmpty={vs => vs.length === 0}
        skeleton={<div aria-hidden className={gridClass}>{Array.from({ length: 12 }, (_, i) => <div key={i} className="grid gap-3 motion-safe:animate-pulse"><div className="aspect-video rounded-tube bg-tube-chip" /><div className="h-4 w-1/2 rounded-tube-sm bg-tube-chip" /></div>)}</div>}
        empty={<Nothing title="Nothing tagged yet">No video has a tag of this type that can be shown just now.</Nothing>}>
        {all => {
          const vs = narrowTagValues(all, q, chosen)
          return vs.length === 0 ? <Nothing title="No tags match">Try fewer words.</Nothing> : (
            <ul aria-label="Tag values" className={gridClass}>
              {vs.map(v => (
                <li key={v.key}>
                  <Link to={tagPath(v.type, v.key)} className="grid content-start gap-3">
                    <Counted n={v.items}><ValuePicture v={v} /></Counted>
                    <span className="grid gap-0.5">
                      <span className="text-tube-base font-medium text-tube-ink">{v.name}</span>
                      <span className="text-tube-sm text-tube-quiet">{videoCount(v.items)}</span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )
        }}
      </DataView>
    </>
  )
}

/** One tag: its videos, in the common list. */
export function TagScreen() {
  const { type = '', key = '' } = useParams()
  const types = useLoad({ queryKey: keys.tagTypes, queryFn: api.tagTypes })
  const load = useLoad({
    queryKey: keys.tag(type, key), queryFn: () => api.tag(type, key),
    describeError: e => (e instanceof HttpError && e.status === 404 ? 'There is no such tag. Tags change as people tag the library, so it may have gone since the link was made.' : describeHttpError(e)),
  })
  const typeName = types.status === 'ready' ? types.data.find(t => t.type === type)?.name : undefined
  return (
    <div className="mx-auto max-w-screen-2xl">
      <DataView error={trouble} state={load} isEmpty={() => false} empty={null}
        skeleton={<div aria-hidden className="grid gap-3 py-4 motion-safe:animate-pulse"><div className="h-8 w-64 rounded-tube-sm bg-tube-chip" /><div className="h-4 w-32 rounded-tube-sm bg-tube-chip" /></div>}>
        {t => (
          <>
            <header className="mb-6 grid gap-2 border-b border-tube-line py-4">
              <h1 className="text-tube-lg font-bold sm:text-tube-xl">{t.name}</h1>
              <p className="flex flex-wrap items-center gap-2 text-tube-sm text-tube-quiet">
                <TagLozenge name={typeName ?? t.type} slot={t.colour} to={tagPath(t.type)} />
                <span>{videoCount(t.items)}</span>
              </p>
            </header>
            <VideoList scope={{ tag: `${t.type}:${t.key}` }} label={`Videos tagged ${t.name}`}
              empty={{ title: 'Nothing to watch here just now', text: 'Every video with this tag is hidden: gone, not offered here, or left out by the settings.' }} />
          </>
        )}
      </DataView>
    </div>
  )
}
