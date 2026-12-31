// The mock server: MSW handlers for every endpoint the app calls, answering like a healthy server.
// One set serves the jsdom tests (Node, tests/utils/server.ts), Storybook (a service worker,
// .storybook/preview.tsx) and the visual suite (Node, strata-visual.config.ts), so the app's real
// fetch, query and DataView code runs in all three and nothing is a module mock.
//
// The named handlers below each replace one route to put a test, story or screenshot into another
// state: `server.use(videosError)` in a test, `msw.use(videosError)` in a story's beforeEach,
// `states: { error: [videosError] }` in the visual config.
import { delay, http, HttpResponse } from 'msw'
import { testcardPlaylist, testcardSegment } from './testcard'
import { effectiveMinutes, parseSchedule } from '../breakSchedule'
import { cursorOf, cursorOfRow, paths, type BreakEvent, type ChannelVisit, type Play, type CacheItem, type Channel, type From, type Progress, type HistorySource, type Pasted, type Settings, type ShownFilters, type StallReport, type Stream, type Suggestion, type SuggestionGroup, type SuggestionSummary, type SyncJob, type Video, type VideoPage, type PlexItem } from '../api'
import { cacheItems, channelHistory, channels, groupMembers, groups, defaultSettings, defaultShown, kindsFor, sampleSegments, episodes, programme, historyDays, historySources, historyStats, library, libraryNew, longChannel, pasteable, quotaNoKey, quotaSpent, quotaUnused, quotaUsage, relatedStatus, report, streams, suggestionGroups, suggestions, syncJobs, systemStatus, systemTrouble, tile, unfinished, videos, plays, manyPlays, playSummary, playSummaryEmpty, channelVisits, tagMembers, tagStats, tagStatsEmpty, tagTypes, tagValueOf, tagsOf, plexFilm, plexGenres, plexRatings, plexStatus, plexTitles } from './fixtures'

/** Today in the machine's own calendar, as the server's `dt.date.today()` is. */
const localDay = () => { const t = new Date(); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}` }

/** GET /api/break from the settings, as src/tubes/server/app.py `get_break` makes it. */
export const breakOf = (s: Settings) => ({ url: s.break_on === 'true' && s.break_url ? s.break_url : null, minutes: effectiveMinutes(Number(s.break_minutes), parseSchedule(s.break_schedule), localDay()), limit_minutes: s.break_limit_minutes })

/** What the mock server holds. Writes change it, so a test can pin a copy and see it pinned. */
export const mock = {
  settings: { ...defaultSettings } as Settings,
  /** Admin's filters for the watching side; the mock only stores them (the lists are not narrowed). */
  shown: { ...defaultShown } as ShownFilters,
  items: [...cacheItems] as CacheItem[],
  plays: [] as string[],
  /** Where each play was started from (null: the page sent none), in order, beside `plays`. */
  playsFrom: [] as (From | null)[],
  /** Where a play of a video picks up, by id (what the server's Continue watching says). */
  resume: {} as Record<string, number>,
  /** Each progress report: the play's number (from 1, in `plays` order) and what it said. */
  reports: [] as { play: number; report: Progress }[],
  /** Each break start and end the page reported. */
  breakEvents: [] as { id: string; event: BreakEvent }[],
  /** Each stall the player reported. */
  stalls: [] as { id: string; report: StallReport }[],
  /** Each visit to a channel's page, and where from. */
  channelViews: [] as { id: string; from: From | null }[],
  /** Continue watching. Empty unless a test or story fills it (`continuing`). */
  unfinished: [] as Video[],
  /** What /stream answers, by video id; anything else answers `ready`. */
  streams: {} as Record<string, Stream>,
  synced: library.synced,
  channels: [...channels] as Channel[],
  job: syncJobs.idle as SyncJob,
  /** Video ids YouTube no longer has, as POST /api/videos/check finds them; `checks` records each call's ids. */
  gone: [] as string[],
  checks: [] as string[][],
  /** The suggestions as the server holds them; following one (POST /api/library with its id) takes it off the list. */
  suggestions: [...suggestions] as Suggestion[],
  followed: [] as string[],
  groups: [...suggestionGroups] as SuggestionGroup[],
  sources: [...historySources] as HistorySource[],
  related: { ...relatedStatus },
  /** Each import's {source, text}. */
  imports: [] as { source: string; text: string }[],
  /** What each play said the browser decodes (null: it said nothing), beside `plays`. */
  decodes: [] as (string[] | null)[],
  /** Plex keys followed, and each listing followed as a channel. */
  plexFollowed: ['101'] as string[],
  plexListings: [] as { section: string; params: Record<string, string>; title: string }[],
  /** How many times the break was read (GET /api/break). */
  breakReads: 0,
}

/** Back to the healthy state: call between tests and stories. */
export function resetMock() {
  mock.settings = { ...defaultSettings }
  mock.shown = { ...defaultShown }
  mock.breakReads = 0
  mock.items = [...cacheItems]
  mock.plays = []
  mock.playsFrom = []
  mock.resume = {}
  mock.reports = []
  mock.breakEvents = []
  mock.stalls = []
  mock.channelViews = []
  mock.unfinished = []
  mock.streams = {}
  mock.synced = library.synced
  mock.channels = [...channels]
  mock.job = syncJobs.idle
  mock.gone = []
  mock.checks = []
  mock.suggestions = [...suggestions]
  mock.followed = []
  mock.groups = [...suggestionGroups]
  mock.sources = [...historySources]
  mock.related = { ...relatedStatus }
  mock.imports = []
  mock.decodes = []
  mock.plexFollowed = ['101']
  mock.plexListings = []
}

/** `GET /api/plex/browse?...` from the Plex fixtures: section 1 lists the films, 2 the shows, narrowed by genre, rating and title. */
export function plexPage(url: string) {
  const p = new URL(url).searchParams
  const kind = p.get('section') === '2' ? 'show' : 'movie'
  const list = plexTitles.filter(t => t.type === kind && (!p.get('genre') || t.genres.includes(p.get('genre')!)) && (!p.get('contentRating') || p.get('contentRating')!.split(',').includes(t.content_rating))
    && (!p.get('title') || t.title.toLowerCase().includes(p.get('title')!.toLowerCase())))
  const start = Number(p.get('start') ?? 0), size = Number(p.get('size') ?? 50)
  const items: PlexItem[] = list.slice(start, start + size).map(({ genres: _g, ...t }) => ({ ...t, followed: mock.plexFollowed.includes(t.key) }))
  const params = Object.fromEntries(['genre', 'contentRating', 'title'].filter(k => p.get(k)).map(k => [k, p.get(k)!]))
  return { items, total: list.length, params }
}

/** `GET /api/suggestions?...` from the held suggestions, as history.suggestions does. */
export function suggestionPage(url: string, list: Suggestion[]) {
  const p = new URL(url).searchParams
  const items = list
    .filter(x => !mock.followed.includes(x.channel_id) && !x.missing)
    .filter(x => (p.get('dismissed') === 'true' ? !!x.dismissed : !x.dismissed))
    .filter(x => !p.get('group') || (p.get('group') === 'none' ? x.group_id === null : String(x.group_id) === p.get('group')))
    .filter(x => !p.get('topic') || x.topics.includes(p.get('topic')!))
    .filter(x => !p.get('kids') || (p.get('kids') === 'true' ? x.made_for_kids === true : x.made_for_kids !== true))
    .filter(x => p.get('pasted') !== 'true' || !!x.pasted)
    .sort(p.get('pasted') === 'true' ? (a, b) => (b.pasted ?? '').localeCompare(a.pasted ?? '') : p.get('order') === 'suggested' ? (a, b) => b.suggested_by - a.suggested_by || b.related_score - a.related_score || b.score - a.score : (a, b) => b.score - a.score || b.related_score - a.related_score)
  return { items, total: items.length }
}

const pastedOnes: Suggestion[] = [{ ...pasteable['https://www.youtube.com/@ropemaking'], pasted: '2026-11-12T05:00:00+00:00' }, { ...pasteable['harbour lights'], pasted: '2026-11-12T04:59:00+00:00' }]

/** `GET /api/suggestions/summary` from the held suggestions. */
export function suggestionSummary(): SuggestionSummary {
  const open = mock.suggestions.filter(x => !mock.followed.includes(x.channel_id) && !x.dismissed)
  const topics = new Map<string, number>()
  for (const x of open) for (const t of x.topics) topics.set(t, (topics.get(t) ?? 0) + 1)
  return {
    sources: mock.sources,
    groups: mock.groups.map(g => ({ ...g, channels: open.filter(x => x.group_id === g.id).length })),
    ungrouped: open.filter(x => x.group_id === null).length,
    topics: [...topics].map(([name, channels]) => ({ name, channels })).sort((a, b) => b.channels - a.channels || a.name.localeCompare(b.name)),
    kids: open.filter(x => x.made_for_kids).length,
    open: open.length,
    dismissed: mock.suggestions.filter(x => x.dismissed && !mock.followed.includes(x.channel_id)).length,
    followed: mock.followed.length,
    refreshed: '2026-11-08T09:00:00+00:00',
    configured: true,
    database: false,
    suggested: open.filter(x => x.suggested_by).length,
    unwatched: open.filter(x => !x.watches).length,
    pasted: open.filter(x => x.pasted).length,
    related: mock.related,
  }
}

/** A sync as the server starts one: running, over these channels (every followed one by default). */
function startSync(ids?: string[] | null): SyncJob {
  if (mock.job.running && ids) return (mock.job = { ...mock.job, total: mock.job.total + ids.length })    // the running sync takes them next
  const todo = ids ?? mock.channels.filter(c => c.follow !== false).map(c => c.id)
  mock.job = { ...syncJobs.idle, running: true, total: todo.length, current: mock.channels.find(c => c.id === todo[0])?.title ?? null, started: '2026-11-09T12:00:00+00:00' }
  return mock.job
}

// Matched as paths, so they answer whatever origin and base the app runs under.
const at = (path: string) => `*${path}`
const down = () => new HttpResponse(null, { status: 503, statusText: 'Service Unavailable' })
const refused = (detail: string, status = 400) => HttpResponse.json({ detail }, { status })

const SORTS: Record<string, (a: Video, b: Video) => number> = {      // as library.SORTS; the sample has no unknown views or lengths worth ordering
  old: (a, b) => cursorOf(a).localeCompare(cursorOf(b)),
  views: (a, b) => (b.views ?? -1) - (a.views ?? -1),
  longest: (a, b) => (b.duration ?? -1) - (a.duration ?? -1),
  shortest: (a, b) => (a.duration ?? 1e12) - (b.duration ?? 1e12),
}
const LENGTHS: Record<string, [number, number]> = { short: [0, 240], medium: [240, 1200], long: [1200, Infinity] }   // as library.LENGTHS

/** Serves `GET /api/videos?channel=&q=&after=&limit=` (and source, length, since, sort, saved; not kind, language, captions, hd or watched, which the sample rows carry nothing for) from a list, as library.videos does: newest first, words in any order, after a cursor. */
export function videoPage(url: string, list: Video[]): VideoPage {
  const p = new URL(url).searchParams
  const words = (p.get('q') ?? '').toLowerCase().split(/\s+/).filter(Boolean)
  const after = p.get('after')
  const limit = Number(p.get('limit') ?? 24)
  const members = p.get('group') ? groupMembers[Number(p.get('group'))] ?? [] : p.get('tag') ? tagMembers[p.get('tag')!] ?? [] : null     // a group's videos in its own order, best first
  if (members) {
    const own = members.map(id => list.find(v => v.id === id)).filter((v): v is Video => !!v).filter(v => words.every(w => v.title.toLowerCase().includes(w)))
    const from = after ? own.findIndex(v => cursorOf(v) === after) + 1 : 0
    return { videos: own.slice(from, from + limit), has_more: own.length > from + limit, also: [] }
  }
  const rest = list
    .filter(v => !p.get('channel') || v.channel_id === p.get('channel'))
    .filter(v => words.every(w => v.title.toLowerCase().includes(w)))
    .filter(v => !p.get('source') || v.platform === p.get('source'))
    .filter(v => !p.get('length') || (v.duration != null && v.duration >= LENGTHS[p.get('length')!][0] && v.duration < LENGTHS[p.get('length')!][1]))
    .filter(v => !p.get('since') || v.published >= p.get('since')!)
    .filter(v => !p.get('saved') || v.cache_state === 'ready')
    .filter(v => !after || cursorOf(v) < after)
  const sort = p.get('sort')
  if (sort && sort !== 'new') rest.sort(SORTS[sort])
  return { videos: rest.slice(0, limit), has_more: rest.length > limit, also: [] }
}

/** A page of rows newest first after a cursor (`at|id`), as viewing.recent and viewing.channel_visits page them. */
export function rowPage<T extends { at: string; id: number }>(url: string, list: T[], keep: (row: T, p: URLSearchParams) => boolean = () => true, limit = 50) {
  const p = new URL(url).searchParams
  const after = p.get('after')
  const rest = list.filter(r => keep(r, p)).filter(r => !after || cursorOfRow(r) < after)        // ISO times of one length, then the id: sorts as text here
  return { items: rest.slice(0, limit), has_more: rest.length > limit }
}

const playMatches = (r: Play, p: URLSearchParams) => (!p.get('outcome') || r.outcome === p.get('outcome')) && (!p.get('source') || r.source === p.get('source'))

const find = (id: string) => videos.find(v => v.id === id) ?? longChannel.find(v => v.id === id) ?? (id === plexFilm.id ? plexFilm : undefined)
const stream = (id: string) => mock.streams[id] ?? streams.ready
const shown = () => videos.filter(v => !mock.gone.includes(v.id))

export const handlers = [
  http.get(at(paths.plex), () => HttpResponse.json(plexStatus)),
  http.get(at('/api/plex/sections/:section/filters/:name'), ({ params }) => HttpResponse.json(params.name === 'genre' ? plexGenres : params.name === 'contentRating' ? plexRatings : [])),
  http.get(at(paths.plexBrowse), ({ request }) => HttpResponse.json(plexPage(request.url))),
  http.post(at(paths.plexFollow), async ({ request }) => {
    const body = (await request.json()) as { key?: string; section?: string; params?: Record<string, string>; title?: string }
    if (body.key) {
      const t = plexTitles.find(x => x.key === body.key)
      if (!t) return refused(`Plex has no item ${body.key}.`, 404)
      mock.plexFollowed.push(t.key)
      if (t.type === 'movie') return HttpResponse.json({ kind: 'video', video: { ...plexFilm, id: `plex-${t.key}`, title: t.title } })
      const channel: Channel = { id: `plex-${t.key}`, platform: 'plex', kind: 'show', title: t.title, handle: null, thumbnail: t.thumb, synced: null, videos: 0, latest: null, total_videos: t.episodes, follow: true, complete: false, hidden: 0, resumable: false, subscribers: null, added: '2026-11-14T12:00:00Z' }
      return HttpResponse.json({ kind: 'channel', channel, sync: mock.job })
    }
    mock.plexListings.push({ section: body.section ?? '', params: body.params ?? {}, title: body.title ?? '' })
    const channel: Channel = { id: `plex-filter-${mock.plexListings.length}`, platform: 'plex', kind: 'filter', title: body.title ?? 'Films', handle: null, thumbnail: null, synced: null, videos: 0, latest: null, total_videos: null, follow: true, complete: false, hidden: 0, resumable: false, subscribers: null, added: '2026-11-14T12:00:00Z' }
    return HttpResponse.json({ kind: 'channel', channel, sync: mock.job })
  }),
  http.post('/_events', () => new HttpResponse(null, { status: 204 })), // the client log's collector, at the site's root
  http.get(at(paths.health), () => HttpResponse.json({ ok: true, version: systemStatus.version })),
  http.get(at(paths.quota), () => HttpResponse.json(quotaUsage)),
  http.get(at(paths.tagStats), () => HttpResponse.json(tagStats)),
  http.get(at(paths.system), () => HttpResponse.json({ ...systemStatus, cache_dir: mock.settings.cache_dir, library: { ...library, synced: mock.synced } })),
  http.get(at(paths.settings), () => HttpResponse.json(mock.settings)),
  http.get(at(paths.shown), () => HttpResponse.json(mock.shown)),
  http.put(at(paths.shown), async ({ request }) => {
    const body = (await request.json()) as Partial<ShownFilters>
    const next = { ...mock.shown, ...body }
    if (next.min_seconds != null && next.max_seconds != null && next.min_seconds > next.max_seconds) return refused('The shortest length must not be longer than the longest.', 400)
    // A made-up count that moves with the filters, so a saved change is seen to do something.
    mock.shown = { ...next, filtered: (next.min_seconds ? 12 : 0) + (next.max_seconds ? 5 : 0) + (next.streams === 'all' ? 3 : 0) + (next.region ? 2 : 0) + (next.languages?.length ? 475 : 0) + (next.captions === 'only' ? 30 : 0) + (next.clips === 'hide' ? next.known_clips : 0) + (next.promos === 'hide' ? next.known_promos : 0) }
    return HttpResponse.json(mock.shown)
  }),
  http.get(at(paths.skipping), () => HttpResponse.json(kindsFor(mock.settings))),
  // The break, as the server reads it from the settings: no page while it is off.
  http.get(at(paths.break), () => { mock.breakReads++; return HttpResponse.json(breakOf(mock.settings)) }),
  // The first video has an intro, a sponsor read and end cards; the rest have nothing to skip.
  http.get(at('/api/videos/:id/subtitles'), ({ params }) => HttpResponse.json({ state: 'ready', tracks: params.id === 'wo000000000' ? [{ file: 'en.vtt', language: 'en', label: 'English' }] : [] })),
  http.get(at('/api/videos/:id/subtitles/:file'), () => new HttpResponse('WEBVTT\n\n00:00.000 --> 00:05.000\nThe first throw of the day.\n', { headers: { 'Content-Type': 'text/vtt' } })),
  http.get(at('/api/videos/:id/segments'), ({ params }) => HttpResponse.json({ segments: params.id === 'wo000000000' ? sampleSegments : [], categories: kindsFor(mock.settings), error: null })),
  http.put(at(paths.settings), async ({ request }) => {
    const body = (await request.json()) as Partial<Settings>
    for (const k of ['data_dir', 'cache_dir'] as const) if (body[k] !== undefined && !/^[/~]/.test(body[k])) return refused(`${k} must be an absolute path`)
    mock.settings = { ...mock.settings, ...body }
    return HttpResponse.json(mock.settings)
  }),
  http.get(at(paths.library), () => HttpResponse.json({ ...library, synced: mock.synced, channels: mock.channels.length })),
  // Adding: "@..." or a channel id is a channel (followed, its sync starts); an 11-character id is a video; "@nobody" is not on YouTube.
  http.post(at(paths.library), async ({ request }) => {
    const { input } = (await request.json()) as { input: string }
    if (input === '@nobody') return refused('YouTube has no channel @nobody.', 404)
    if (/^[\w-]{11}$/.test(input)) return HttpResponse.json({ kind: 'video', video: { ...videos[0], id: input, title: 'A video added on its own' } })
    const suggested = mock.suggestions.find(x => x.channel_id === input || x.link === input)
    if (suggested) mock.followed.push(suggested.channel_id)
    const known = mock.channels.find(c => c.id === input || c.handle === input)
    const channel: Channel = known ? { ...known, follow: true } : { id: 'UCnew0000000000000000005', platform: 'youtube', kind: 'channel', hidden: 0, title: 'Paper Planes', handle: input.startsWith('@') ? input : null, thumbnail: tile(320, 'P'), synced: null, videos: 0, latest: null, follow: true, complete: false, resumable: false, total_videos: 48, subscribers: 900, added: '2026-11-09T12:00:00Z' }
    mock.channels = known ? mock.channels.map(c => (c === known ? channel : c)) : [...mock.channels, channel].sort((a, b) => a.title.localeCompare(b.title))
    return HttpResponse.json({ kind: 'channel', channel, sync: startSync([channel.id]) })
  }),
  http.get(at(paths.sync), () => HttpResponse.json(mock.job)),
  http.post(at(paths.sync), async ({ request }) => {
    if (mock.job.running) return refused('A sync is already running; it says how far it has got.', 409)
    const body = (await request.json().catch(() => null)) as { channels?: string[] | null } | null
    return HttpResponse.json(startSync(body?.channels))
  }),
  http.get(at(paths.channels), () => HttpResponse.json(mock.channels)),
  // A channel's overview: the library's channel and the suggestion as the mock holds them, and a made-up history for any channel either knows.
  http.get(at('/api/channels/:id/overview'), ({ params }) => {
    const id = String(params.id)
    const library = mock.channels.find(c => c.id === id) ?? null
    const suggestion = mock.suggestions.find(x => x.channel_id === id) ?? null
    if (!library && !suggestion) return refused(`Nothing is known of channel ${id}.`, 404)
    const followed = mock.followed.includes(id)
    const title = library?.title ?? suggestion!.title
    return HttpResponse.json({
      channel_id: id, title, thumbnail: library?.thumbnail ?? suggestion?.thumbnail ?? null, handle: library?.handle ?? suggestion?.handle ?? null,
      library: followed ? { ...(library ?? channels[0]), id, title, follow: true } : library, suggestion: suggestion && { ...suggestion, in_library: !!library || suggestion.in_library },
      group: suggestion?.group_id ? mock.groups.find(g => g.id === suggestion.group_id) ?? null : null, configured: true,
      history: suggestion || library?.id === 'UCworkshop00000000000001' ? channelHistory(title) : { watches: 0, videos: 0, first: null, last: null, sources: [], periods: [], videos_top: [] },
    })
  }),
  http.get(at(paths.tagTypes), () => HttpResponse.json(tagTypes)),
  http.get(at('/api/tag-types/:type/values'), ({ params }) => params.type === 'nope' ? refused('There is no tag type “nope”: add it first (tubes tag type add NAME).', 404) : HttpResponse.json(Object.keys(tagMembers).filter(r => r.startsWith(`${String(params.type)}:`)).map(r => tagValueOf(r)).sort((a, b) => b.items - a.items))),
  http.get(at('/api/tags/:type/:key'), ({ params }) => {
    const ref = `${String(params.type)}:${String(params.key)}`
    return tagMembers[ref] ? HttpResponse.json(tagValueOf(ref)) : refused(`There is no tag ${ref}.`, 404)
  }),
  http.get(at(paths.groups), () => HttpResponse.json(groups)),
  http.get(at('/api/channels/:id'), ({ params }) => {
    const c = mock.channels.find(c => c.id === params.id)
    return c ? HttpResponse.json(c) : refused(`There is no channel ${params.id} in the library.`, 404)
  }),
  http.delete(at('/api/channels/:id'), ({ params }) => {
    const c = mock.channels.find(c => c.id === params.id)
    if (!c) return refused(`There is no channel ${params.id} in the library.`, 404)
    mock.channels = mock.channels.filter(x => x !== c)
    return HttpResponse.json({ channel: c.id, videos: c.videos })
  }),
  http.post(at('/api/channels/:id/restart'), ({ params }) => {
    const c = mock.channels.find(c => c.id === params.id)
    if (!c) return refused(`There is no channel ${params.id} in the library.`, 404)
    mock.channels = mock.channels.map(x => (x === c ? { ...x, videos: 0, complete: false, synced: null } : x))
    return HttpResponse.json({ channel: c.id, videos: c.videos, sync: mock.job.running ? mock.job : startSync([c.id]) })
  }),
  // A video in `mock.gone` is left out of the lists and says when it went, as the server does once it is hidden.
  http.get(at(paths.playSummary), () => HttpResponse.json(playSummary)),
  http.get(at(paths.plays), ({ request }) => HttpResponse.json(rowPage(request.url, plays, playMatches))),
  http.get(at(paths.channelVisits), ({ request }) => HttpResponse.json(rowPage<ChannelVisit>(request.url, channelVisits))),
  http.get(at(paths.continueWatching), () => HttpResponse.json(mock.unfinished.filter(v => !mock.gone.includes(v.id)))),
  http.post(at('/api/plays/:id'), async ({ params, request }) => {
    const report = (await request.json()) as Progress
    mock.reports.push({ play: Number(params.id), report })
    const share = report.length ? report.watched / report.length : 0
    return HttpResponse.json({ outcome: !report.watched ? 'none' : share >= 0.9 ? 'full' : share >= 0.1 ? 'partial' : 'short' })
  }),
  http.post(at('/api/videos/:id/break-event'), async ({ params, request }) => {
    mock.breakEvents.push({ id: String(params.id), event: (await request.json()) as BreakEvent })
    return new HttpResponse(null, { status: 204 })
  }),
  http.post(at('/api/videos/:id/stall'), async ({ params, request }) => {
    mock.stalls.push({ id: String(params.id), report: (await request.json()) as StallReport })
    return new HttpResponse(null, { status: 204 })
  }),
  http.post(at('/api/channels/:id/views'), async ({ params, request }) => {
    const body = (await request.json()) as Partial<From>
    mock.channelViews.push({ id: String(params.id), from: body.source ? (body as From) : null })
    return HttpResponse.json({ id: mock.channelViews.length })
  }),
  http.get(at(paths.similarToLast), ({ request }) => HttpResponse.json(shown().slice(0, Number(new URL(request.url).searchParams.get('count') ?? 12)))),
  http.get(at('/api/videos/:id/up-next'), ({ params, request }) => HttpResponse.json(shown().filter(v => v.id !== params.id).slice(0, Number(new URL(request.url).searchParams.get('count') ?? 12)))),
  http.get(at(paths.videos), ({ request }) => HttpResponse.json(videoPage(request.url, shown()))),
  http.get(at('/api/videos/:id'), ({ params }) => {
    const found = find(String(params.id))
    const v = found && mock.gone.includes(found.id) ? { ...found, gone: '2026-11-09T12:00:00+00:00' } : found
    const plays = mock.plays.filter(p => p === params.id).length
    return v ? HttpResponse.json({ ...v, plays, tags: tagsOf(v.id), last_played: plays ? '2026-11-09T09:30:00+00:00' : null }) : refused(`There is no video ${params.id} in the library.`, 404)
  }),
  http.post(at(paths.check), async ({ request }) => {
    const { ids } = (await request.json()) as { ids: string[] }
    mock.checks.push(ids)
    const hidden = ids.filter(id => mock.gone.includes(id))
    return HttpResponse.json({ checked: ids.length, gone: hidden.length, back: 0, hidden })
  }),
  http.post(at('/api/videos/:id/play'), async ({ params, request }) => {
    const id = String(params.id)
    if (!find(id)) return refused(`There is no video ${id} in the library.`, 404)
    const { decodes, ...body } = (await request.json().catch(() => ({}))) as Partial<From> & { decodes?: string[] }
    mock.plays.push(id); mock.playsFrom.push(body.source ? (body as From) : null); mock.decodes.push(decodes ?? null)
    const copy = find(id)?.platform === 'plex' && decodes?.includes('hevc') ? `${id}~native` : id      // as fetcher.plex_copy: the file's own video for a browser that decodes it
    return HttpResponse.json({ ...stream(copy), copy, play_id: mock.plays.length, resume: mock.resume[id] ?? null })
  }),
  http.get(at('/api/videos/:id/stream'), ({ params }) => HttpResponse.json(stream(String(params.id)))),
  // The player's own requests: every copy plays the same two-second test card (testcard.ts), so Storybook and the visual suite play
  // real media in Chromium. jsdom cannot play media, so there they only need to answer.
  http.get(at('/api/media/:id/:name'), ({ params }) => String(params.name).endsWith('.m3u8')
    ? new HttpResponse(testcardPlaylist, { headers: { 'Content-Type': 'application/vnd.apple.mpegurl' } })
    : new HttpResponse(testcardSegment(), { headers: { 'Content-Type': 'video/mp2t' } })),
  http.get(at(paths.cache), () => HttpResponse.json(report(mock.items))),
  http.get(at(paths.suggestionsSummary), () => HttpResponse.json(suggestionSummary())),
  http.post(at(paths.suggestionsRefresh), () => HttpResponse.json({ channels: mock.suggestions.length, groups: mock.groups.length, grouped: 5, looked_up: 0, missing: 0, error: null, summary: suggestionSummary() })),
  http.post(at(paths.suggestionsImport), async ({ request }) => {
    const b = (await request.json()) as { source: string; text: string }
    if (!b.text.includes('Watched')) return refused('That is not a Google Takeout watch history (watch-history.json or watch-history.html).')
    mock.imports.push(b)
    const watches = (b.text.match(/Watched/g) ?? []).length
    mock.sources = [...mock.sources.filter(x => x.source !== b.source), { source: b.source, watches, channels: 1, first: '2026-01-01T10:00:00+00:00', last: '2026-02-01T10:00:00+00:00' }].sort((a, c) => a.source.localeCompare(c.source))
    return HttpResponse.json({ source: b.source, watches, first: '2026-01-01T10:00:00+00:00', last: '2026-02-01T10:00:00+00:00', refresh: { channels: 7, groups: 2, grouped: 5, looked_up: 0, missing: 0, error: null } })
  }),
  // History: a start within the last 40 days answers by day; a source answers the same, smaller; a year before the history answers nothing.
  http.get(at(paths.history), ({ request }) => {
    const p = new URL(request.url).searchParams
    const start = p.get('start'), end = p.get('end')
    const base = end && end < '2019-06' ? { ...historyStats, watches: 0, videos: 0, channels: 0, periods: [], channels_top: [], videos_top: [], first: null, last: null }
      : start && start >= '2026-09-30' ? historyDays : historyStats
    const one = p.get('source') ? { watches: Math.round(base.watches / 2) } : {}
    const followed = (id: string) => mock.followed.includes(id) || mock.channels.some(c => c.id === id && c.follow !== false)
    return HttpResponse.json({ ...base, ...one, channels_top: base.channels_top.map(c => ({ ...c, followed: c.followed || followed(c.channel_id) })), sources: mock.sources, configured: true })
  }),
  http.post(at(paths.suggestionsPaste), async ({ request }) => {
    const { text } = (await request.json()) as { text: string }
    const out: Pasted = { found: [], already: [], problems: [] }
    for (const input of text.split('\n').map(l => l.trim()).filter(Boolean)) {
      const x = pasteable[input.toLowerCase()] ?? pasteable[input]
      const known = mock.suggestions.find(y => y.link === input || y.title.toLowerCase() === input.toLowerCase())
      if (known && mock.followed.includes(known.channel_id)) out.already.push({ input, title: known.title })
      else if (x) {
        out.found.push({ input, platform: x.platform, channel_id: x.channel_id, title: x.title })
        mock.suggestions = [...mock.suggestions.filter(y => y.channel_id !== x.channel_id), { ...x, pasted: '2026-11-12T05:00:00+00:00' }]
      } else out.problems.push({ input, error: 'Neither YouTube nor iPlayer has a channel or programme by that name.' })
    }
    return HttpResponse.json(out)
  }),
  http.get(at(paths.suggestions), ({ request }) => HttpResponse.json(suggestionPage(request.url, mock.suggestions))),
  http.put(at('/api/suggestions/groups/:id'), async ({ params, request }) => {
    const { name } = (await request.json()) as { name: string }
    const g = mock.groups.find(x => String(x.id) === params.id)
    if (!g) return refused(`There is no group ${String(params.id)}.`, 404)
    const named = { ...g, name: name.trim() || g.name, named: !!name.trim() }
    mock.groups = mock.groups.map(x => (x === g ? named : x))
    return HttpResponse.json(named)
  }),
  http.put(at('/api/suggestions/:id'), async ({ params, request }) => {
    const { dismissed } = (await request.json()) as { dismissed: boolean }
    const x = mock.suggestions.find(y => y.channel_id === params.id)
    if (!x) return refused(`There is no suggestion ${String(params.id)}.`, 404)
    const now = { ...x, dismissed: dismissed ? '2026-11-09T12:00:00+00:00' : null }
    mock.suggestions = mock.suggestions.map(y => (y === x ? now : y))
    return HttpResponse.json(now)
  }),
  http.post(at('/api/suggestions/:id/videos'), ({ params }) => {
    const x = mock.suggestions.find(y => y.channel_id === params.id)
    if (!x) return refused(`There is no suggestion ${String(params.id)}.`, 404)
    mock.suggestions = mock.suggestions.map(y => (y === x ? { ...y, in_library: true } : y))
    return HttpResponse.json({ added: x.videos - 2, already: x.in_library ? 2 : 0, missing: x.in_library || x.videos > 300 ? 2 : 0 })
  }),
  http.put(at('/api/cache/:id'), async ({ params, request }) => {
    const { pinned } = (await request.json()) as { pinned: boolean }
    const found = mock.items.find(i => i.video_id === params.id)
    if (!found) return refused(`${params.id} is not in the cache`, 404)
    mock.items = mock.items.map(i => (i === found ? { ...i, pinned, protected: pinned ? 'pinned' : i.protected === 'pinned' ? null : i.protected } : i))
    return HttpResponse.json({ ...found, pinned })
  }),
  http.delete(at('/api/cache/:id'), ({ params }) => {
    const found = mock.items.find(i => i.video_id === params.id)
    if (!found) return refused(`${params.id} is not in the cache`, 404)
    mock.items = mock.items.filter(i => i !== found)
    return HttpResponse.json({ video_id: found.video_id, freed: found.bytes })
  }),
  http.post(at(paths.evict), () => {
    const gone = mock.items.filter(i => i.state === 'failed')
    mock.items = mock.items.filter(i => i.state !== 'failed')
    return HttpResponse.json({ evicted: gone.map(i => ({ video_id: i.video_id, title: i.title, bytes: i.bytes, score: i.score })), freed: 0, dry_run: false })
  }),
]

// States. A request that never answers is "loading"; 503 is a server that is down. The app's query
// client retries once, so an error shows after about a second (tests turn retries off).

export const systemLoading = http.get(at(paths.system), () => delay('infinite'))
export const systemError = http.get(at(paths.system), down)
export const systemInTrouble = http.get(at(paths.system), () => HttpResponse.json(systemTrouble))

export const quotaLoading = http.get(at(paths.quota), () => delay('infinite'))
export const quotaError = http.get(at(paths.quota), down)
/** YouTube refused a call today: nothing more until the reset. */
export const quotaIsSpent = http.get(at(paths.quota), () => HttpResponse.json(quotaSpent))
export const quotaNothingYet = http.get(at(paths.quota), () => HttpResponse.json(quotaUnused))
export const quotaWithoutKey = http.get(at(paths.quota), () => HttpResponse.json(quotaNoKey))

/** A break page to take with Break now: a plain page of its own with no text (a system font differs by machine), so a screenshot shows what surrounds it. */
export const breakPage = http.get(at(paths.break), () =>
  HttpResponse.json({ url: 'data:text/html,<body style="margin:0;height:100vh;display:grid;place-items:center;background:%23235"><div style="width:120px;height:120px;border-radius:60px;background:%23fc3"></div></body>', minutes: 20, limit_minutes: 10 }))

/** Breaks on, with a schedule that lies in the past (so the sentence about today does not change with the date): 40 minutes a day from
 *  the start of 2025, easing to 15 by the end of that spring. */
export const breaksScheduled = http.get(at(paths.settings), () =>
  HttpResponse.json({ ...mock.settings, break_on: 'true', break_url: '/games/play', break_schedule: '2025-01-01=40,2025-03-01=25,2025-06-01=15' }))
export const settingsLoading = http.get(at(paths.settings), () => delay('infinite'))
export const settingsError = http.get(at(paths.settings), down)
export const saveSettingsFails = http.put(at(paths.settings), down)
export const shownLoading = http.get(at(paths.shown), () => delay('infinite'))
export const shownError = http.get(at(paths.shown), down)
/** Filters already set: videos under 3 minutes and past streams left out. */
export const shownSet = http.get(at(paths.shown), () => HttpResponse.json({ ...defaultShown, min_seconds: 180, max_seconds: null, streams: 'all', region: 'GB', languages: ['en'], unknown_language: 'hide', captions: 'only', clips: 'hide', promos: 'hide', filtered: 15 } satisfies ShownFilters))

export const syncFails = http.post(at(paths.sync), () => refused('YouTube cannot be asked without YOUTUBE_API_KEY in the server’s environment.', 503))
/** The sync in one state from the first answer on: `msw.use(syncIn('running'))`. */
export const syncIn = (state: keyof typeof syncJobs) => http.get(at(paths.sync), () => HttpResponse.json(syncJobs[state]))
/** The server has no YouTube key: nothing can be added or synced. */
export const libraryNoKey = http.get(at(paths.library), () => HttpResponse.json({ ...library, configured: false }))
/** A key and no channels: the first visit. */
export const libraryFirstVisit = [http.get(at(paths.library), () => HttpResponse.json(libraryNew)), http.get(at(paths.channels), () => HttpResponse.json([]))]
export const libraryLoading = http.get(at(paths.library), () => delay('infinite'))
export const addFails = http.post(at(paths.library), () => down())
export const removeChannelFails = http.delete(at('/api/channels/:id'), down)

export const channelsLoading = http.get(at(paths.channels), () => delay('infinite'))
export const channelsEmpty = http.get(at(paths.channels), () => HttpResponse.json([]))
export const channelsError = http.get(at(paths.channels), down)


export const similarToLastLoading = http.get(at(paths.similarToLast), () => delay('infinite'))
export const similarToLastEmpty = http.get(at(paths.similarToLast), () => HttpResponse.json([]))
export const similarToLastError = http.get(at(paths.similarToLast), down)
export const upNextLoading = http.get(at('/api/videos/:id/up-next'), () => delay('infinite'))
export const upNextEmpty = http.get(at('/api/videos/:id/up-next'), () => HttpResponse.json([]))
export const upNextError = http.get(at('/api/videos/:id/up-next'), down)

export const videosLoading = http.get(at(paths.videos), () => delay('infinite'))
export const videosError = http.get(at(paths.videos), down)
/** The library holds just these videos (newest first, paged as the server does). */
export const videosFrom = (list: Video[]) => http.get(at(paths.videos), ({ request }) => HttpResponse.json(videoPage(request.url, list)))
/** No videos at all: before the first sync. */
export const videosNone = videosFrom([])
/** A search for a misspelt word (`videosMeant(['bird'], null)`): with near words, the first one's videos; with only a respelling offered, the videos of the words typed. */
export const videosMeant = (also: string[], did_you_mean: string | null) => http.get(at(paths.videos), ({ request }) =>
  HttpResponse.json({ ...videoPage(also.length ? request.url.replace(/([?&])q=[^&]*/, `$1q=${also[0]}`) : request.url, videos), also, did_you_mean }))
/** A channel with 60 videos: three pages of 24. */
export const videosLong = videosFrom(longChannel)
/** The first page arrives; every page after it fails, so the list shows its Try again row. */
export const videosLaterPageError = http.get(at(paths.videos), ({ request }) =>
  new URL(request.url).searchParams.has('after') ? down() : HttpResponse.json(videoPage(request.url, longChannel)),
)

/** The first page arrives; every page after it never does, so the list shows its skeleton rows. */
export const videosLaterPageLoading = http.get(at(paths.videos), async ({ request }) => {
  if (new URL(request.url).searchParams.has('after')) await delay('infinite')
  return HttpResponse.json(videoPage(request.url, longChannel))
})

export const videoLoading = http.get(at('/api/videos/:id'), () => delay('infinite'))
/** Viewing: nothing played yet. */
export const viewingEmpty = [
  http.get(at(paths.playSummary), () => HttpResponse.json(playSummaryEmpty)),
  http.get(at(paths.plays), () => HttpResponse.json({ items: [], has_more: false })),
  http.get(at(paths.channelVisits), () => HttpResponse.json({ items: [], has_more: false })),
]
/** Viewing: plays over several pages. */
export const playsLong = http.get(at(paths.plays), ({ request }) => HttpResponse.json(rowPage(request.url, manyPlays, playMatches)))
/** Viewing: the first page arrives, the next never does. */
export const playsLaterPageLoading = http.get(at(paths.plays), async ({ request }) => {
  if (new URL(request.url).searchParams.has('after')) await delay('infinite')
  return HttpResponse.json(rowPage(request.url, manyPlays, playMatches))
})
export const viewingLoading = [http.get(at(paths.playSummary), () => delay('infinite')), http.get(at(paths.plays), () => delay('infinite')), http.get(at(paths.channelVisits), () => delay('infinite'))]
export const viewingError = [http.get(at(paths.playSummary), down), http.get(at(paths.plays), down), http.get(at(paths.channelVisits), down)]

/** Three videos part watched lately (Continue watching on Home, first in Up next). */
export const continuing = http.get(at(paths.continueWatching), () => HttpResponse.json(unfinished))
export const continueError = http.get(at(paths.continueWatching), down)

export const plexLoading = http.get(at(paths.plex), () => delay('infinite'))
export const plexError = http.get(at(paths.plex), down)
export const plexNotSetUp = http.get(at(paths.plex), () => HttpResponse.json({ configured: false, reachable: false, version: null, sections: [] }))
export const plexUnreachable = http.get(at(paths.plex), () => HttpResponse.json({ configured: true, reachable: false, version: null, error: 'Plex could not be reached: Connection refused.', sections: [] }))
export const plexChoicesLoading = http.get(at('/api/plex/sections/:section/filters/:name'), () => delay('infinite'))
export const plexChoicesError = http.get(at('/api/plex/sections/:section/filters/:name'), down)
export const plexBrowseLoading = http.get(at(paths.plexBrowse), () => delay('infinite'))
export const plexFollowFails = http.post(at(paths.plexFollow), () => refused('Plex refused the request (500).', 502))
/** A library long enough to page through: 120 films. */
export const plexManyFilms = http.get(at(paths.plexBrowse), ({ request }) => {
  const p = new URL(request.url).searchParams
  const start = Number(p.get('start') ?? 0), size = Number(p.get('size') ?? 50)
  const all = Array.from({ length: 120 }, (_, i) => ({ key: String(1000 + i), type: 'movie', title: `Film ${String(i + 1).padStart(3, '0')}`, year: 2000 + (i % 25), thumb: null, summary: null, content_rating: 'gb/PG', episodes: null, section: '1', followed: false }))
  return HttpResponse.json({ items: all.slice(start, start + size), total: all.length, params: {} })
})

export const playLoading = http.post(at('/api/videos/:id/play'), () => delay('infinite'))
export const playFails = http.post(at('/api/videos/:id/play'), () => refused('3 videos are already being fetched; try again when one finishes.'))

export const cacheLoading = http.get(at(paths.cache), () => delay('infinite'))
export const cacheError = http.get(at(paths.cache), down)
export const cacheAllWhole = http.get(at(paths.cache), () => HttpResponse.json(report(mock.items.filter(i => i.state === 'ready'))))
export const cacheEmpty = http.get(at(paths.cache), () => HttpResponse.json(report([])))
/** Over the 95% line: 960 GB of 1000 GB. */
export const cacheNearlyFull = http.get(at(paths.cache), () => HttpResponse.json(report(mock.items.map(i => ({ ...i, bytes: i.state === 'failed' ? 0 : 192 * 1e9 })))))
export const pinFails = http.put(at('/api/cache/:id'), down)
export const dropFails = http.delete(at('/api/cache/:id'), down)
export const evictFails = http.post(at(paths.evict), down)

/** The video's copy is in one state from the first answer on: `msw.use(...streamIn('fetching'))`. */
export const streamIn = (state: keyof typeof streams) => [
  http.post(at('/api/videos/:id/play'), () => HttpResponse.json({ ...streams[state], play_id: 1, resume: null })),
  http.get(at('/api/videos/:id/stream'), () => HttpResponse.json(streams[state])),
]

export const suggestionsLoading = http.get(at(paths.suggestions), () => delay('infinite'))
export const suggestionsError = http.get(at(paths.suggestions), down)
export const summaryLoading = http.get(at(paths.suggestionsSummary), () => delay('infinite'))
export const summaryError = http.get(at(paths.suggestionsSummary), down)
/** No history imported yet: the page is the import form. */
export const suggestionsFirstVisit = http.get(at(paths.suggestionsSummary), () => HttpResponse.json({ ...suggestionSummary(), sources: [], groups: [], topics: [], open: 0, dismissed: 0, ungrouped: 0, kids: 0, suggested: 0, unwatched: 0, related: { sources: 0, asked: 0, due: 0, failed: 0, last: null } }))
/** No history imported, but the followed channels' related channels are in: only those are suggested. */
export const suggestionsRelatedOnly = [
  http.get(at(paths.suggestionsSummary), () => HttpResponse.json({ ...suggestionSummary(), sources: [], groups: [], ungrouped: 2, open: 2, dismissed: 0, suggested: 2, unwatched: 2, kids: 0, topics: [{ name: 'Hobby', channels: 1 }], related: { sources: 19, asked: 19, due: 0, failed: 0, last: '2026-11-08T08:00:00+00:00' } })),
  http.get(at(paths.suggestions), ({ request }) => HttpResponse.json(suggestionPage(request.url, mock.suggestions.filter(x => !x.watches).map(x => ({ ...x, group_id: null }))))),
]
/** YouTube has not been asked about related channels yet. */
export const relatedNotAsked = http.get(at(paths.suggestionsSummary), () => HttpResponse.json({ ...suggestionSummary(), suggested: 0, unwatched: 0, related: { sources: 24, asked: 0, due: 24, failed: 0, last: null } }))
/** The server has no YouTube key: nothing can be followed or added. */
export const suggestionsNoKey = http.get(at(paths.suggestionsSummary), () => HttpResponse.json({ ...suggestionSummary(), configured: false }))
export const followFails = http.post(at(paths.library), () => refused('YouTube refused the request (403: the key has used its quota for today (it resets at midnight Pacific time)).', 502))
export const pasteFails = http.post(at(paths.suggestionsPaste), down)
/** A list was pasted in: one YouTube channel and one iPlayer programme are suggested, and the page shows only those. */
export const suggestionsPasted = [
  http.get(at(paths.suggestions), ({ request }) => HttpResponse.json(suggestionPage(request.url, [...mock.suggestions, ...pastedOnes]))),
  http.get(at(paths.suggestionsSummary), () => HttpResponse.json({ ...suggestionSummary(), open: suggestionSummary().open + pastedOnes.length, pasted: pastedOnes.length })),
]
export const addWatchedFails = http.post(at('/api/suggestions/:id/videos'), down)
export const dismissFails = http.put(at('/api/suggestions/:id'), down)
export const renameFails = http.put(at('/api/suggestions/groups/:id'), down)
export const refreshQuota = http.post(at(paths.suggestionsRefresh), () => HttpResponse.json({ channels: 7, groups: 2, grouped: 5, looked_up: 0, missing: 0, error: 'YouTube refused the request (403: quota).', summary: suggestionSummary() }))
/** More channels match than the server sends: the list says it shows the first ones. */
export const suggestionsTruncated = http.get(at(paths.suggestions), ({ request }) => HttpResponse.json({ ...suggestionPage(request.url, mock.suggestions), total: 250 }))
export const historyLoading = http.get(at(paths.history), () => delay('infinite'))
export const historyError = http.get(at(paths.history), down)
export const historyNone = http.get(at(paths.history), () => HttpResponse.json({ ...historyStats, watches: 0, videos: 0, channels: 0, periods: [], channels_top: [], videos_top: [], first: null, last: null, sources: [] }))
/** One account only: no account choice. */
export const historyOneAccount = http.get(at(paths.history), () => HttpResponse.json({ ...historyStats, sources: [historySources[0]] }))
/** The server has no YouTube key: no channel can be followed from History. */
export const historyNoKey = http.get(at(paths.history), () => HttpResponse.json({ ...historyStats, sources: historySources, configured: false }))
export const overviewLoading = http.get(at('/api/channels/:id/overview'), () => delay('infinite'))
export const overviewError = http.get(at('/api/channels/:id/overview'), down)

/** The library also has an iPlayer programme (fixtures.programme) with two series of episodes. */
export const withProgramme = [
  http.get(at(paths.channels), () => HttpResponse.json([...channels, programme])),
  http.get(at(`/api/channels/${programme.id}`), () => HttpResponse.json(programme)),
  http.get(at(paths.videos), ({ request }) => HttpResponse.json(videoPage(request.url, [...episodes, ...videos]))),
  http.get(at(`/api/videos/${episodes[0].id}`), () => HttpResponse.json({ ...episodes[0], plays: 0, last_played: null })),
]

export const tagStatsNone = http.get(at(paths.tagStats), () => HttpResponse.json(tagStatsEmpty))
export const tagStatsError = http.get(at(paths.tagStats), down)
