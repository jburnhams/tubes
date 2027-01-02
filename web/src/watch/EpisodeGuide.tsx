// What is known of a programme's episodes (src/tubes/episodes.py). On the Watch page, "About this episode": for each source, what it says,
// the first source open and the others a click away. On a programme's page, the guide: its episodes by series, in order, with a box for
// words and a select for each thing the guide can be narrowed by.
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useLoad } from 'strata-react'
import { api, keys, withBase, type EpisodeGuide, type GuideEpisode, type VideoEpisode } from '../api'
import { fromState, useHere } from './from'

type Source = VideoEpisode['sources'][number]

function Fact({ f }: { f: Source['facts'][number] }) {
  let body: ReactNode
  if (f.kind === 'link') body = <ul className="flex flex-wrap gap-x-3">{f.values.map((v, i) => <li key={i}><a href={v.url!.startsWith('api/') ? withBase(v.url!) : v.url!} target="_blank" rel="noreferrer" className="font-medium underline">{v.value}</a></li>)}</ul>
  else if (f.kind === 'list') body = <ul className="flex flex-wrap gap-2">{f.values.map((v, i) => <li key={i} className="rounded-full bg-tube-chip px-3 py-0.5">{v.value}</li>)}</ul>
  else body = f.values.map((v, i) => <p key={i} className="whitespace-pre-line">{v.value}</p>)
  return (
    <div className="grid gap-1">
      <dt className="text-tube-quiet">{f.label}</dt>
      <dd className="grid gap-1">{body}</dd>
    </div>
  )
}

function From({ source, open }: { source: Source; open: boolean }) {
  return (
    <details open={open} className="rounded-tube border border-tube-line p-3">
      <summary className="cursor-pointer font-medium">{source.name}</summary>
      <dl className="mt-3 grid gap-3">{source.facts.map(f => <Fact key={f.field} f={f} />)}</dl>
      {source.url && <a href={source.url} target="_blank" rel="noreferrer" className="mt-3 inline-block text-tube-quiet underline">Read it at {source.name}</a>}
    </details>
  )
}

/** Nothing for a video that is no episode a guide knows, or while that is being asked. */
export function AboutEpisode({ id }: { id: string }) {
  const load = useLoad({ queryKey: keys.videoEpisodes(id), queryFn: () => api.videoEpisodes(id) })
  if (load.status !== 'ready') return null
  return load.data.map(e => { const [series, episode] = e.sources.some(s => s.key === 'oak') ? ['Unit', 'lesson'] : ['Series', 'episode']; return (
    <section key={e.id} aria-label={`About ${series.toLowerCase()} ${e.season}, ${episode} ${e.number}`} className="grid gap-2 text-tube-sm">
      <h2 className="text-tube-base font-medium">{series} {e.season}, {episode} {e.number}: {e.title}</h2>
      {e.sources.map((s, i) => <From key={s.key} source={s} open={i === 0} />)}
    </section>
  ) })
}

/** The episodes that have every word (in the title, the headline or a narrowing value) and each value chosen. */
export function narrowEpisodes(episodes: GuideEpisode[], words: string, chosen: Record<string, string>): GuideEpisode[] {
  const want = words.toLowerCase().split(/\s+/).filter(Boolean)
  return episodes.filter(e => {
    const text = [e.title, e.headline, ...Object.values(e.values).flat()].join(' ').toLowerCase()
    return want.every(w => text.includes(w)) && Object.entries(chosen).every(([field, v]) => !v || e.values[field]?.includes(v))
  })
}

function Row({ e, rank }: { e: GuideEpisode; rank: number }) {
  const here = useHere()
  const body = (
    <>
      <span className="w-10 shrink-0 text-right tabular-nums text-tube-quiet">{e.number}</span>
      {e.video?.thumbnail ? <img src={e.video.thumbnail} alt="" loading="lazy" className="aspect-video w-32 shrink-0 rounded-tube-sm object-cover" /> : <span aria-hidden className="aspect-video w-32 shrink-0 rounded-tube-sm bg-tube-chip" />}
      <span className="grid min-w-0 content-start gap-1">
        <span className="text-tube-base font-medium">{e.title}</span>
        {e.headline && <span className="text-tube-sm text-tube-quiet">{e.headline}</span>}
        {!e.video && <span className="text-tube-xs text-tube-quiet">Not in the library</span>}
      </span>
    </>
  )
  return (
    <li>
      {e.video
        ? <Link to={`/watch/${encodeURIComponent(e.video.id)}`} state={fromState(here, rank)} className="flex gap-3">{body}</Link>
        : <div className="flex gap-3">{body}</div>}
    </li>
  )
}

const field = 'h-10 rounded-full border border-tube-field-line bg-tube-field px-4 text-tube-sm text-tube-ink focus:border-tube-focus focus:outline-none'

export function Guide({ guide, series: word = 'Series' }: { guide: EpisodeGuide; series?: string }) {
  const [words, setWords] = useState('')
  const [chosen, setChosen] = useState<Record<string, string>>({})
  const found = narrowEpisodes(guide.episodes, words, chosen)
  const series = [...new Set(found.map(e => e.season))]
  return (
    <div className="grid gap-8">
      <div className="flex flex-wrap gap-2">
        <input type="search" value={words} onChange={e => setWords(e.target.value)} placeholder="Search the episodes" aria-label="Search the episodes" className={`${field} max-w-md flex-1`} />
        {guide.filters.map(f => (
          <select key={f.field} aria-label={f.label} value={chosen[f.field] ?? ''} onChange={e => setChosen({ ...chosen, [f.field]: e.target.value })} className={field}>
            <option value="">{f.label}: any</option>
            {f.values.map(v => <option key={v} value={v}>{v}</option>)}
          </select>
        ))}
      </div>
      {series.length === 0 && <p role="status" className="text-tube-base text-tube-quiet">No episode matches.</p>}
      {series.map(n => (
        <section key={n} aria-label={`${word} ${n}`} className="grid gap-4">
          <h2 className="text-tube-lg font-bold">{word} {n}</h2>
          <ul className="grid gap-4">{found.filter(e => e.season === n).map((e, i) => <Row key={e.id} e={e} rank={i} />)}</ul>
        </section>
      ))}
    </div>
  )
}
