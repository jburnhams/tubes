// The one question: "What do the automatic tags amount to?" Nobody edits tags by hand: `tubes tag-sync` rebuilds the Plex and iPlayer ones from their
// metadata, keeping only the values enough items share. So this page only reads: the finding says how many values there are and what they cover, then per type
// (in the menu's order) its values, what is tagged, how many videos have one, the values only one item has (usually noise: raise the sync's minimum) and the
// biggest values. The read is polled like the other admin pages; a poll that fails keeps the last counts and says how old they are.
import { DataTable, DataView, EmptyState, Metric, MetricStrip, PageHeader, Skeleton, StaleNotice, TableSkeleton, format, useLoad, type Column } from 'strata-react'
import { api, keys, type TagStats } from '../api'

type Row = TagStats['types'][number]

/** The page's finding. */
export function describeTags(s: TagStats): string {
  const values = s.types.reduce((n, t) => n + t.values, 0)
  if (!values) return 'There are no tags yet. Run `tubes tag-sync` to build them from Plex and iPlayer.'
  const by = Object.entries(s.sources).map(([k, n]) => `${format.integer(n)} from ${k}`).join(', ')
  return `${format.count(values, 'tag value')} in ${format.count(s.types.length, 'type')}, ${by}. They cover ${format.integer(Math.max(...s.types.map(t => t.videos)))} of ${format.count(s.videos, 'video')} at best.`
}

const columns: Column<Row>[] = [
  { key: 'type', header: 'Type', cell: t => t.name },
  { key: 'values', header: 'Values', numeric: true, cell: t => format.integer(t.values) },
  { key: 'items', header: 'Tagged', numeric: true, cell: t => format.integer(t.items) },
  { key: 'videos', header: 'Videos', numeric: true, cell: t => format.integer(t.videos) },
  { key: 'single', header: 'Single-item values', numeric: true, cell: t => (t.single ? format.integer(t.single) : '–') },
  { key: 'sources', header: 'From', cell: t => Object.entries(t.sources).map(([k, n]) => `${k} ${format.integer(n)}`).join(', ') || '–' },
  { key: 'top', header: 'Biggest', cell: t => t.top.map(v => `${v.name} (${format.integer(v.items)})`).join(', ') || '–' },
]

function Skeletons() {
  return (
    <div className="grid gap-8" aria-hidden>
      <Skeleton className="h-20 w-full" />
      <TableSkeleton rows={4} columns={7} />
    </div>
  )
}

export function TagStatsScreen() {
  const load = useLoad({ queryKey: keys.tagStats, queryFn: api.tagStats, refetchInterval: 60_000 })
  return (
    <>
      <PageHeader title="Tags" scope="The automatic tags built from Plex and iPlayer" finding={load.status === 'ready' ? { text: describeTags(load.data) } : undefined} />
      <DataView
        state={load}
        isEmpty={s => !s.types.length}
        skeleton={<Skeletons />}
        staleNotice={stale => <StaleNotice stale={stale} shown={when => `These counts are from ${when}.`} />}
        empty={<EmptyState title="No tags yet">`tubes tag-sync` builds them from Plex and iPlayer; run it and they show here.</EmptyState>}
      >
        {s => (
          <div className="grid gap-6">
            <MetricStrip label="Tags">
              <Metric label="Types" value={format.integer(s.types.length)} />
              <Metric label="Values" value={format.integer(s.types.reduce((n, t) => n + t.values, 0))} />
              <Metric label="Tags" value={format.integer(Object.values(s.sources).reduce((n, c) => n + c, 0))} note="Across videos and channels" />
            </MetricStrip>
            <DataTable caption="Tags by type" columns={columns} rows={s.types} rowKey={t => t.type} />
          </div>
        )}
      </DataView>
    </>
  )
}
