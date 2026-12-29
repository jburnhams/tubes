// Sample data for the mock server (handlers.ts): the same records answer the unit and integration
// tests, every Storybook story and the visual suite's screenshots, so a screen looks the same in
// each. Dates are fixed, so screenshots do not change from day to day. Pictures are flat SVG
// tiles as data URLs, so nothing is fetched from outside.
import type { SkipMode, PlexChoice, PlexSection, PlexStatus, CacheItem, CacheReport, Channel, ChannelVisit, Outcome, Play, PlaySource, PlaySummary, Segment, SegmentKind, ChannelOverview, HistorySource, HistoryStats, LibraryStatus, QuotaTotals, QuotaUsage, RelatedStatus, Settings, ShownFilters, Stream, Suggestion, SuggestionGroup, SyncJob, SystemStatus, Video, VideoGroup, ContinueVideo, TagOut, TagType, TagValue, TagStats } from '../api'

export const GB = 1e9

export const defaultSettings: Settings = {
  data_dir: '/srv/tubes',
  cache_dir: '/srv/tubes/cache',
  cache_limit_gb: 1000,
  max_height: 1080,
  player_client: 'visionos',
  cookies_from_browser: '',
  half_life_days: 30,
  protect_days: 7,
  prefetch_seconds: 20,
  prefetch_per_day: 150,
  prefetch_up_next: 6,
  ytdlp: 'yt-dlp',
  ffmpeg: 'ffmpeg',
  history_url: '',
  history_table: '',
  sort_model: '', sort_usd: 2,
  up_next_engine: 'true', loudness_on: 'true', loudness_target: -16,
  break_on: 'false', break_url: '', break_minutes: 20, break_limit_minutes: 10, break_schedule: '',
  skip_sponsor: 'auto', skip_selfpromo: 'ask', skip_interaction: 'ask', skip_intro: 'ask', skip_outro: 'ask', skip_preview: 'ask', skip_hook: 'off', skip_filler: 'off', skip_music_offtopic: 'off',
}

/** The kinds of segment the player can skip (src/tubes/segments.py), without their settings (`kindsFor` adds them). */
export const segmentKinds: Omit<SegmentKind, 'mode'>[] = [
  { id: 'sponsor', label: 'Sponsor', detail: 'A paid promotion or sponsor read.' },
  { id: 'selfpromo', label: 'Self-promotion', detail: "Unpaid promotion: the creator's own merchandise, Patreon or other channels." },
  { id: 'interaction', label: 'Subscribe reminder', detail: 'A reminder to like, subscribe or follow.' },
  { id: 'intro', label: 'Intro', detail: 'An intro or title sequence (iPlayer marks these on its programmes).' },
  { id: 'outro', label: 'Credits and end cards', detail: 'Credits or end cards (iPlayer marks where its credits start).' },
  { id: 'preview', label: 'Preview or recap', detail: 'A preview of what is coming, or a recap of what came before.' },
  { id: 'hook', label: 'Hook or greeting', detail: 'A teaser or greeting at the start, before the video gets going.' },
  { id: 'filler', label: 'Filler or tangent', detail: 'A tangent or joke that is not needed to follow the video.' },
  { id: 'music_offtopic', label: 'Non-music section', detail: 'The talking or other parts of a music video that are not the music.' },
]

export const kindsFor = (s: Settings): SegmentKind[] => segmentKinds.map(k => ({ ...k, mode: (s as Record<string, unknown>)[`skip_${k.id}`] as SkipMode | undefined ?? 'off' }))

/** A first video's skippable parts: an intro, a sponsor read and end cards, so the timeline, the Skip button and an automatic skip all show. */
export const sampleSegments: Segment[] = [
  { category: 'intro', start: 0, end: 12, action: 'skip' },
  { category: 'sponsor', start: 60, end: 95, action: 'skip' },
  { category: 'outro', start: 360, end: 400, action: 'skip' },
]

/** A flat picture of one colour with a lighter disc whose place depends on `label`: a stand-in thumbnail. No text: an SVG inside an <img>
 *  draws text in the machine's own fonts, which the visual suite cannot pin, and another machine's glyphs failed the CI screenshots. */
export function tile(hue: number, label: string): string {
  const n = [...label].reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180"><rect width="320" height="180" fill="hsl(${hue} 45% 55%)"/><circle cx="${60 + (n * 37) % 200}" cy="${50 + (n * 23) % 80}" r="36" fill="hsl(${hue} 45% 72%)"/></svg>`
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`
}

const names = [
  { id: 'UCworkshop00000000000001', title: 'Workshop Notes', handle: '@workshopnotes', hue: 28 },
  { id: 'UCnightsky00000000000002', title: 'Night Sky', handle: '@nightsky', hue: 230 },
  { id: 'UCkitchen000000000000003', title: 'Kitchen Science', handle: '@kitchenscience', hue: 140 },
  { id: 'UCcoasts0000000000000004', title: 'Rivers and Coasts', handle: null, hue: 190 },
]

const topics: Record<string, string[]> = {
  'Workshop Notes': ['Building a bird box', 'Sharpening a chisel', 'A shelf from one board', 'Gluing up a table top', 'Fixing a wobbly chair', 'Cutting dovetails by hand'],
  'Night Sky': ['Finding the Plough', 'What a meteor shower is', 'The Moon through binoculars', 'Why stars twinkle', 'Saturn this month', 'Spotting the space station'],
  'Kitchen Science': ['Why bread rises', 'Making butter in a jar', 'Red cabbage colour test', 'Crystals from salt', 'How ice cream freezes', 'Floating eggs'],
  'Rivers and Coasts': ['Where a river starts', 'How waves shape cliffs', 'Rock pools at low tide', 'Why the sea is salty', 'Building a sand dam', 'Following a stream'],
}

const day = (n: number) => new Date(Date.UTC(2026, 0, 20) - n * 86_400_000).toISOString().replace('.000Z', 'Z')

/** `n` videos per channel, newest first by channel order, one every few days back from 20 January 2026. */
export function makeVideos(perChannel = 6): Video[] {
  const out: Video[] = []
  names.forEach((c, ci) => {
    for (let i = 0; i < perChannel; i++) {
      const id = `${c.title.slice(0, 2).toLowerCase()}${String(i).padStart(9, '0')}`.slice(0, 11)
      out.push({
        id, platform: 'youtube', channel_id: c.id, channel: c.title, series: null, episode: null, expires: null,
        title: topics[c.title][i % topics[c.title].length] + (i >= topics[c.title].length ? ` (part ${Math.floor(i / topics[c.title].length) + 1})` : ''),
        published: day(i * 4 + ci), duration: 240 + ((i * 97 + ci * 31) % 1500), thumbnail: tile(c.hue, String(i + 1)), views: 1000 + i * 37,
        cache_state: null, cache_bytes: null, gone: null,
      })
    }
  })
  return out.sort((a, b) => (a.published === b.published ? b.id.localeCompare(a.id) : b.published.localeCompare(a.published)))
}

export const videos: Video[] = makeVideos().map(v =>
  v.id === 'wo000000000' ? { ...v, cache_state: 'ready', cache_bytes: 0.42 * GB }
    : v.id === 'ni000000000' ? { ...v, cache_state: 'fetching', cache_bytes: 0.05 * GB }
      : v.id === 'ki000000001' ? { ...v, cache_state: 'failed', cache_bytes: 0 } : v)

/** Continue watching: three videos part watched lately, the last played first, each with where it stopped. */
export const unfinished: ContinueVideo[] = (['ri000000002', 'wo000000003', 'ni000000001'] as const).map((id, i) => {
  const v = videos.find(x => x.id === id)!
  const resume = Math.round(v.duration! * [0.62, 0.25, 0.4][i])
  return { ...v, resume, progress: Math.round((resume / v.duration!) * 1e4) / 1e4 }
})

/** Groups of videos, which may overlap, largest first as the server lists them: one across two channels, one within one, one without a picture.
 *  Each group's videos are in order of how well they represent it, not of date. */
export const groupMembers: Record<number, string[]> = {
  3: videos.filter(v => /star|moon|space|wave|sea|tide/i.test(v.title)).map(v => v.id).reverse(),
  1: videos.filter(v => v.id.startsWith('wo')).map(v => v.id).slice(0, 4),
  2: videos.filter(v => /bird|bread/i.test(v.title)).map(v => v.id),
}
const groupOf = (id: number, name: string, kind: string, pictured = true): VideoGroup => {
  const best = videos.find(v => v.id === groupMembers[id][0])!
  return { id, name, kind, videos: groupMembers[id].length, thumbnail: pictured ? best.thumbnail : null, thumbnail_video: pictured ? best.id : null }
}
export const groups: VideoGroup[] = [groupOf(3, 'Sky and sea', 'topic'), groupOf(1, 'Workshop basics', 'show or franchise'), groupOf(2, 'Birds and bread', 'mixed', false)]

/** Curated tags: two types (a colour slot each), their values and the videos each holds. A video can be in several, of one type or of two. */
export const tagTypes: TagType[] = [{ type: 'theme', name: 'Theme', colour: 0, values: 2 }, { type: 'occasion', name: 'Occasion', colour: 1, values: 1 }]
export const tagMembers: Record<string, string[]> = {
  'theme:birds': videos.filter(v => /bird|bread/i.test(v.title)).map(v => v.id),
  'theme:woodwork': videos.filter(v => v.id.startsWith('wo')).map(v => v.id).slice(0, 4),
  'occasion:spring': videos.filter(v => /bird|star/i.test(v.title)).map(v => v.id),
}
const tagName: Record<string, string> = { 'theme:birds': 'Birds', 'theme:woodwork': 'Woodwork', 'occasion:spring': 'Spring' }
export const tagValueOf = (ref: string, pictured = true): TagValue => {
  const [type, key] = ref.split(':')
  const pick = videos.find(v => v.id === tagMembers[ref][0])!
  return { type, key, name: tagName[ref], colour: tagTypes.find(t => t.type === type)!.colour, items: tagMembers[ref].length, thumbnail: pictured ? pick.thumbnail : null, thumbnail_item: pictured ? pick.id : null }
}
/** A video's tags as its page lists them: its own, in the order of the types. */
export const tagsOf = (id: string): TagOut[] => Object.keys(tagMembers).filter(r => tagMembers[r].includes(id)).map(r => { const v = tagValueOf(r); return { type: v.type, key: v.key, name: v.name, colour: v.colour } })

/** A long channel, for paging: 60 videos, so its list needs three pages of 24. */
export const longChannel: Video[] = Array.from({ length: 60 }, (_, i) => ({
  ...videos[0], id: `lo${String(i).padStart(9, '0')}`, title: `Episode ${60 - i}`, published: day(i), thumbnail: tile(28, String(60 - i)), cache_state: null, cache_bytes: null,
}))

/** How far each sample channel's sync has got: two up to date, one still reading back, one only here for videos added one by one. */
const syncState: Record<string, Partial<Channel>> = {
  'Workshop Notes': { follow: true, complete: true, resumable: false, total_videos: 6, subscribers: 12_400 },
  'Night Sky': { follow: true, complete: true, resumable: false, total_videos: 6, subscribers: 88_100 },
  'Kitchen Science': { follow: true, complete: false, resumable: true, total_videos: 214, subscribers: 3_050, hidden: 3 },
  'Rivers and Coasts': { follow: false, complete: false, resumable: false, total_videos: null, subscribers: null, synced: null },     // no counts: carried over from before they were kept
}

export const channels: Channel[] = names.map(c => {
  const own = videos.filter(v => v.channel_id === c.id)
  return { id: c.id, platform: 'youtube' as const, kind: 'channel', hidden: 0, follow: true, complete: true, resumable: false, total_videos: null, subscribers: null, title: c.title, handle: c.handle, thumbnail: c.handle ? tile(c.hue, c.title.slice(0, 1)) : null, synced: '2026-11-09T06:00:00Z', videos: own.length, latest: own[0]?.published ?? null, added: '2026-01-10T12:00:00Z', ...syncState[c.title] }
}).sort((a, b) => a.title.localeCompare(b.title))

/** The background sync in each sample state. `idle` is a server that has not synced since it started. */
const idle: SyncJob = { running: false, total: 0, done: 0, current: null, added: 0, gone: 0, errors: [], started: null, finished: null }
export const syncJobs = {
  idle,
  running: { ...idle, running: true, total: 3, done: 1, current: 'Night Sky', added: 42, started: '2026-11-09T11:58:00+00:00' } as SyncJob,
  done: { ...idle, total: 3, done: 3, added: 57, gone: 2, started: '2026-11-09T11:58:00+00:00', finished: '2026-11-09T11:59:10+00:00' } as SyncJob,
  failed: { ...idle, total: 3, done: 3, added: 12, started: '2026-11-09T11:58:00+00:00', finished: '2026-11-09T11:59:10+00:00', errors: [{ channel: 'UCkitchen000000000000003', title: 'Kitchen Science', error: 'YouTube refused the request (403: the key has used its quota for today (it resets at midnight Pacific time)).' }, { channel: null, title: null, error: 'The sync stopped: the database could not be reached.' }] } as SyncJob,
}

/** Admin's filters as a new server has them: nothing left out but streams live now or scheduled. */
export const defaultShown: ShownFilters = {
  min_seconds: null, max_seconds: null, streams: 'current', region: null, languages: [], unknown_language: 'show', captions: 'any', clips: 'show', promos: 'show', known_clips: 1840, known_promos: 126, filtered: 0,
  language_counts: [{ code: 'en', videos: 41_200 }, { code: null, videos: 5_400 }, { code: 'fr', videos: 380 }, { code: 'de', videos: 95 }],
}

export const library: LibraryStatus = { synced: '2026-11-09T06:00:00+00:00', channels: channels.length, videos: videos.length, hidden: 3, live: 0, filtered: 0, configured: true }
export const libraryEmpty: LibraryStatus = { synced: null, channels: 0, videos: 0, hidden: 0, live: 0, filtered: 0, configured: false }
/** A key, but no channels yet. */
export const libraryNew: LibraryStatus = { ...libraryEmpty, configured: true }

/** Nothing measured yet: the player plays it as it is. */
const unmeasured: Stream['loudness'] = { gain: null, measured: 0, integrated: null, peak: null, final: false }
const none: Stream = { state: 'none', segments: 0, seconds: 0, complete: false, playable: false, error: null, formats: null, bytes: 0, plays: 0, last_played: null, loudness: unmeasured }

/** What `/stream` answers for a video in each sample state. */
export const streams = {
  none,
  fetching: { ...none, state: 'fetching', formats: '1080p AV1 + AAC', plays: 1, last_played: '2026-11-09T09:00:00+00:00' } as Stream,
  playable: { ...none, state: 'fetching', segments: 3, seconds: 12, bytes: 6_400_000, playable: true, formats: '1080p AV1 + AAC', plays: 1, last_played: '2026-11-09T09:00:00+00:00', loudness: { gain: 1.413, measured: 12, integrated: -25.2, peak: -9.1, final: false } } as Stream,
  ready: { ...none, state: 'ready', segments: 152, seconds: 606, bytes: 412_000_000, complete: true, playable: true, formats: '1080p VP9 + AAC', plays: 4, last_played: '2026-11-09T09:00:00+00:00', loudness: { gain: 0.708, measured: 606, integrated: -13, peak: -0.4, final: true } } as Stream,
  failed: { ...none, state: 'failed', error: 'Video unavailable. This video is private.', formats: null, plays: 1, last_played: '2026-11-09T09:00:00+00:00' } as Stream,
}

const item = (v: Video, over: Partial<CacheItem>): CacheItem => ({
  video_id: v.id, title: v.title, channel: v.channel, state: 'ready', bytes: 0.4 * GB, started: '2026-11-01T10:00:00+00:00', finished: '2026-11-01T10:03:00+00:00',
  formats: '1080p AV1 + AAC', error: null, pinned: false, plays: 1, last_played: '2026-11-02T18:00:00+00:00', score: 0.6, protected: null, ...over,
})

export const cacheItems: CacheItem[] = [
  item(videos[0], { plays: 9, score: 7.1, last_played: '2026-11-09T08:00:00+00:00', protected: 'played in the last day', bytes: 0.42 * GB }),
  item(videos[3], { pinned: true, plays: 3, score: 2.2, protected: 'pinned', bytes: 0.61 * GB, formats: '1080p VP9 + AAC' }),
  item(videos[5], { plays: 2, score: 0.9 }),
  item(videos[1], { state: 'fetching', bytes: 0.05 * GB, finished: null, plays: 1, score: 1, last_played: '2026-11-09T09:00:00+00:00', protected: 'fetching' }),
  item(videos[8], { plays: 0, score: 0, last_played: null, protected: 'not played yet', bytes: 0.33 * GB }),
  item(videos[6], { state: 'partial', bytes: 0.002 * GB, plays: 0, score: 0, last_played: null, protected: 'not played yet' }),
  item(videos[2], { state: 'failed', bytes: 0, error: 'Video unavailable. This video is private.', formats: null, plays: 1, score: 0.1, finished: '2026-11-03T10:00:00+00:00' }),
]

/** Builds a report from items: what the server works out (sizes in bytes, thresholds at 95% and 90%). */
export function report(items: CacheItem[], limit = 1000 * GB): CacheReport {
  const by = (s: CacheItem['state']) => items.filter(i => i.state === s).length
  const size = (s: CacheItem['state']) => items.filter(i => i.state === s).reduce((n, i) => n + i.bytes, 0)
  const states = ['fetching', 'partial', 'ready', 'failed'] as const
  return {
    used: items.reduce((n, i) => n + i.bytes, 0), limit, high: 0.95 * limit, low: 0.9 * limit, count: items.length,
    by_state: Object.fromEntries(states.map(s => [s, by(s)])) as CacheReport['by_state'], bytes_by_state: Object.fromEntries(states.map(s => [s, size(s)])) as CacheReport['bytes_by_state'], items,
  }
}

export const systemStatus: SystemStatus = {
  version: '0.1.0',
  python: '3.13.1',
  platform: 'Linux 6.17.7-arch1-1',
  ytdlp: '2026.10.26',
  ffmpeg: 'ffmpeg version 8.0 Copyright (c) 2000-2025 the FFmpeg developers',
  can_fetch: true,
  data_dir: defaultSettings.data_dir,
  cache_dir: defaultSettings.cache_dir,
  cache: (({ items: _items, ...rest }) => rest)(report(cacheItems)),
  fetching: [videos[1].id],
  disk: { total: 10_000 * GB, used: 6_120 * GB, free: 3_880 * GB },
  library,
}

/** The same server with yt-dlp missing, nothing synced and its disk nearly full. */
export const systemTrouble: SystemStatus = { ...systemStatus, ytdlp: null, can_fetch: false, library: libraryEmpty, fetching: [], disk: { total: 10_000 * GB, used: 9_700 * GB, free: 300 * GB } }

/** The watch histories behind the suggestions: two, as from two accounts. */
export const historySources: HistorySource[] = [
  { source: 'home', watches: 4_210, channels: 380, first: '2019-03-02T18:00:00+00:00', last: '2026-10-30T19:12:00+00:00' },
  { source: 'work', watches: 1_288, channels: 140, first: '2023-01-10T08:30:00+00:00', last: '2026-09-02T12:40:00+00:00' },
]

const suggestion = (n: number, title: string, hue: number, s: Partial<Suggestion>): Suggestion => ({
  channel_id: `UCsuggest${String(n).padStart(15, '0')}`, title, handle: `@${title.toLowerCase().replace(/[^a-z]/g, '')}`, thumbnail: tile(hue, title), watches: 10, videos: 8,
  first: '2024-02-01T10:00:00+00:00', last: '2026-10-01T10:00:00+00:00', score: 5, group_id: null, subscribers: 10_000, total_videos: 120, topics: [], made_for_kids: null,
  missing: false, dismissed: null, in_library: false, suggested_by: 0, related_score: 0, suggested_from: [], platform: 'youtube', pasted: null,
  link: `https://www.youtube.com/channel/UCsuggest${String(n).padStart(15, '0')}`, ...s,
})

/** One no history has watches for, only pointed at by related channels. */
const related = (n: number, title: string, hue: number, s: Partial<Suggestion>): Suggestion =>
  suggestion(n, title, hue, { watches: 0, videos: 0, first: null, last: null, score: 0, ...s })

/** Channels from the history, best score first: two groups (one named), one ungrouped, one made for kids, one with a video in the library;
 * some also pointed at by related channels, and two that only related channels point at (one with no picture or details yet). */
export const suggestions: Suggestion[] = [
  suggestion(1, 'Bike Repairs', 20, { watches: 412, videos: 380, score: 140.2, group_id: 1, topics: ['Hobby', 'Vehicle'], total_videos: 2_900, last: '2026-10-28T19:00:00+00:00', suggested_by: 2, related_score: 1.3, suggested_from: ['Workshop Notes', 'Model Railways'] }),
  suggestion(2, 'Puppet Theatre', 300, { watches: 248, videos: 89, score: 120.5, group_id: 2, topics: ['Entertainment', 'Film'], made_for_kids: true, last: '2026-10-30T07:00:00+00:00' }),
  suggestion(3, 'Model Railways', 100, { watches: 180, videos: 172, score: 61.9, group_id: 1, topics: ['Hobby'], last: '2026-09-07T20:00:00+00:00', in_library: true, suggested_by: 1, related_score: 0.33, suggested_from: ['Workshop Notes'] }),
  suggestion(4, 'Garden Birds', 140, { watches: 96, videos: 90, score: 33.4, group_id: 1, topics: ['Lifestyle'], total_videos: null }),
  suggestion(5, 'Counting Songs', 50, { watches: 51, videos: 39, score: 30.1, group_id: 2, topics: ['Music'], made_for_kids: true }),
  suggestion(6, 'Old Synth Sounds', 260, { watches: 105, videos: 48, score: 9.8, topics: ['Electronic music', 'Music'], last: '2023-08-02T22:00:00+00:00', thumbnail: null }),
  related(8, 'Lathe Turning', 40, { group_id: 1, topics: ['Hobby'], total_videos: 640, suggested_by: 5, related_score: 3.6, suggested_from: ['Workshop Notes', 'Bike Repairs', 'Model Railways'] }),
  related(9, 'Canal Boats', 220, { thumbnail: null, handle: null, subscribers: null, total_videos: null, suggested_by: 2, related_score: 0.5, suggested_from: ['Garden Birds', 'Workshop Notes'] }),
  suggestion(7, 'City Walks', 200, { watches: 12, videos: 12, score: 2.1, group_id: null, dismissed: '2026-11-01T10:00:00+00:00', last: null }),
]

/** Asking YouTube about related channels: every source asked this week, one failed. */
export const relatedStatus: RelatedStatus = { sources: 24, asked: 24, due: 0, failed: 1, last: '2026-11-08T08:00:00+00:00' }

/** What the stand-in finds when a list is pasted, by what was typed (a link or a name, any case): a YouTube channel and an iPlayer programme. */
export const pasteable: Record<string, Suggestion> = {
  'https://www.youtube.com/@ropemaking': related(20, 'Rope Making', 10, { handle: '@ropemaking', topics: ['Hobby'], total_videos: 210 }),
  'https://www.bbc.co.uk/iplayer/episodes/b0000001': related(21, 'Harbour Lights', 190, { channel_id: 'b0000001', platform: 'iplayer', handle: null, subscribers: null, total_videos: 12, link: 'https://www.bbc.co.uk/iplayer/episodes/b0000001' }),
}
pasteable['harbour lights'] = pasteable['https://www.bbc.co.uk/iplayer/episodes/b0000001']

export const suggestionGroups: SuggestionGroup[] = [
  { id: 1, name: 'Making and mending', named: true, channels: 3 },
  { id: 2, name: 'Puppet Theatre, Counting Songs', named: false, channels: 2 },
]

/** What was watched, by month over a year (with one quiet month), the top channels (one followed) and videos. */
export const historyStats: Omit<HistoryStats, 'sources'> = {
  configured: true, watches: 2_140, videos: 1_610, channels: 212, first: '2025-11-12T08:00:00+00:00', last: '2026-10-30T19:12:00+00:00', by: 'month',
  periods: [['2025-11', 120], ['2025-12', 210], ['2026-01', 340], ['2026-02', 180], ['2026-04', 90], ['2026-05', 260], ['2026-06', 310], ['2026-07', 150], ['2026-08', 140], ['2026-09', 190], ['2026-10', 150]].map(([period, watches]) => ({ period: String(period), watches: Number(watches) })),
  channels_top: [
    { channel_id: 'UCsuggest000000000000002', title: 'Puppet Theatre', watches: 248, videos: 89, last: '2026-10-30T07:00:00+00:00', followed: false },
    { channel_id: 'UCworkshop00000000000001', title: 'Workshop Notes', watches: 201, videos: 150, last: '2026-10-28T19:00:00+00:00', followed: true },
    { channel_id: 'UCsuggest000000000000001', title: 'Bike Repairs', watches: 96, videos: 90, last: '2026-09-07T20:00:00+00:00', followed: false },
  ],
  videos_top: [
    { video_id: 'pu000000001', title: 'The puppet who lost his hat', channel_id: 'UCsuggest000000000000002', channel: 'Puppet Theatre', watches: 14, last: '2026-10-30T07:00:00+00:00' },
    { video_id: 'wo000000000', title: 'Building a bird box', channel_id: 'UCworkshop00000000000001', channel: 'Workshop Notes', watches: 9, last: '2026-10-20T19:00:00+00:00' },
    { video_id: 'gone0000001', title: null, channel_id: null, channel: null, watches: 3, last: '2026-02-01T10:00:00+00:00' },
  ],
}

/** The same over 30 days, by day. */
export const historyDays: Omit<HistoryStats, 'sources'> = {
  ...historyStats, watches: 64, videos: 50, channels: 12, by: 'day', first: '2026-10-11T08:00:00+00:00',
  periods: Array.from({ length: 20 }, (_, i) => ({ period: `2026-10-${String(i + 11).padStart(2, '0')}`, watches: (i * 7) % 6 + (i % 4 === 0 ? 0 : 1) })).filter(p => p.watches > 0),
}

const totals = (units: number, failed = 0, refused = 0): QuotaTotals => ({ calls: units, units, failed, refused })
/** A day's units split the way a sync-heavy day splits, all from 1-unit calls. */
const quotaDay = (day: string, units: number, refused = 0): QuotaUsage['days'][number] => ({
  day, ...totals(units, refused, refused),
  purposes: units ? { sync: Math.round(units * 0.9), recheck: 50, past: units - Math.round(units * 0.9) - 50 } : ({} as Record<string, number>),
})

/** The quota at 04:00 Pacific on 9 November (12:00 UTC, the visual suite's clock): the night's syncs and a few adds, with the last 30 days behind it. */
export const quotaUsage: QuotaUsage = {
  configured: true, limit: 10_000, day: '2026-11-09', used: 1_712, remaining: 8_288, resets: '2026-11-10T08:00:00+00:00', refused: null,
  today: {
    ...totals(1_712, 2),
    purposes: [{ purpose: 'sync', ...totals(1_640) }, { purpose: 'recheck', ...totals(50) }, { purpose: 'past', ...totals(12) }, { purpose: 'add', ...totals(8, 2) }, { purpose: 'reported', ...totals(2) }],
    endpoints: [{ endpoint: 'playlistItems', ...totals(1_198) }, { endpoint: 'videos', ...totals(502) }, { endpoint: 'channels', ...totals(12, 2) }],
    hours: [{ hour: 0, ...totals(820, 2) }, { hour: 2, ...totals(14) }, { hour: 3, ...totals(878) }],
  },
  days: [
    quotaDay('2026-11-09', 1_712),
    ...Array.from({ length: 29 }, (_, i) => {
      const d = new Date(Date.UTC(2026, 10, 8 - i)).toISOString().slice(0, 10)
      if (d === '2026-11-01') return quotaDay(d, 10_000, 3)                                    // the first full sync of the library ran out
      if (d === '2026-11-02') return quotaDay(d, 7_400)                                        // and finished the next day
      if (d < '2026-10-31') return quotaDay(d, 0)                                              // before the library was managed here
      return quotaDay(d, 2_100 + ((i * 337) % 900))
    }),
  ],
}

/** YouTube refused a call at 11:20 UTC: the quota is spent (by another user of the key too) until the reset. */
export const quotaSpent: QuotaUsage = {
  ...quotaUsage, used: 9_870, remaining: 0, refused: '2026-11-09T11:20:00+00:00',
  today: {
    ...quotaUsage.today, ...totals(9_870, 4, 3),
    purposes: [{ purpose: 'sync', ...totals(9_420, 3, 3) }, { purpose: 'recheck', ...totals(450, 1) }],
    endpoints: [{ endpoint: 'playlistItems', ...totals(6_930, 3, 3) }, { endpoint: 'videos', ...totals(2_928, 1) }, { endpoint: 'channels', ...totals(12) }],
  },
  days: [quotaDay('2026-11-09', 9_870, 3), ...quotaUsage.days.slice(1)],
}

/** A key and nothing asked yet today. */
export const quotaUnused: QuotaUsage = {
  ...quotaUsage, used: 0, remaining: 10_000, today: { ...totals(0), purposes: [], endpoints: [], hours: [] }, days: [quotaDay('2026-11-09', 0), ...quotaUsage.days.slice(1)],
}

/** No key on the server and nothing ever counted. */
export const quotaNoKey: QuotaUsage = { ...quotaUnused, configured: false, days: quotaUnused.days.map(d => quotaDay(d.day, 0)) }

/** A channel's watch history for the overview: two accounts, a quiet month, and three videos (one in the library). */
export function channelHistory(title: string): ChannelOverview['history'] {
  return {
    watches: 58, videos: 41, first: '2025-12-02T18:00:00+00:00', last: '2026-10-28T19:00:00+00:00',
    sources: [{ source: 'home', watches: 50 }, { source: 'work', watches: 8 }],
    periods: [['2025-12', 6], ['2026-01', 12], ['2026-03', 9], ['2026-04', 14], ['2026-05', 7], ['2026-06', 10]].map(([period, watches]) => ({ period: String(period), watches: Number(watches) })),
    videos_top: [
      { video_id: 'wo000000000', title: `${title}: the one watched most`, watches: 6, last: '2026-10-28T19:00:00+00:00', in_library: true },
      { video_id: 'xx000000001', title: `${title}: a favourite`, watches: 4, last: '2026-06-01T19:00:00+00:00', in_library: false },
      { video_id: 'xx000000002', title: null, watches: 1, last: '2026-01-01T19:00:00+00:00', in_library: false },
    ],
  }
}

/** An iPlayer programme kept as a channel: two series of three episodes, newest first. They expire far in the future, so screenshots
 *  (taken on whatever day) never show "Leaves iPlayer"; the wording is tested in the unit suite with a fixed clock. */
export const programme: Channel = {
  id: 'b0harbour1', platform: 'iplayer', kind: 'programme', hidden: 0, resumable: false, subscribers: null, title: 'Harbour Lights', handle: null, thumbnail: tile(205, 'H'), synced: '2026-11-09T06:00:00Z', videos: 6,
  latest: day(0), total_videos: 6, follow: true, complete: true, added: '2026-01-10T12:00:00Z',
}

export const episodes: Video[] = [2, 1].flatMap(series => [3, 2, 1].map(n => ({
  id: `m0hb${series}${n}000`.slice(0, 8), platform: 'iplayer' as const, channel_id: programme.id, channel: programme.title, title: `Chapter ${n}`,
  published: day((2 - series) * 30 + (3 - n) * 7), duration: 3540, thumbnail: tile(205, `${series}${n}`), views: null,
  cache_state: null, cache_bytes: null, gone: null, expires: '2099-01-01T00:00:00Z', series: `Series ${series}`, episode: n,
})))


/** Viewing: plays over the two days before the visual suite's clock (9 Nov 2026 12:00), newest first, one of every source and outcome. */
const playSpecs: [string, PlaySource, string | null, number | null, number, Outcome][] = [
  // video, source, detail, rank, share seen, outcome
  ['wo000000000', 'home', null, 0, 0.97, 'full'],
  ['ni000000001', 'continue', null, 1, 0.4, 'partial'],
  ['ki000000002', 'up_next', 'wo000000000', 3, 0.04, 'short'],
  ['ri000000002', 'search', 'rock pools', 0, 0.62, 'partial'],
  ['wo000000003', 'channel', 'UCworkshop00000000000001', 2, 0.25, 'partial'],
  ['ni000000000', 'link', null, null, 0, 'none'],
  ['ki000000000', 'home', null, 5, 1, 'full'],
  ['ri000000000', 'up_next', 'ki000000000', 0, 0.91, 'full'],
]

/** One play as the server sends it, from a video in the sample library. */
export function makePlay(n: number, [id, source, detail, rank, share, outcome]: (typeof playSpecs)[number], at: string): Play {
  const v = videos.find(x => x.id === id)!
  const watched = Math.round(v.duration! * share)
  const named = source === 'up_next' ? videos.find(x => x.id === detail)?.title : source === 'channel' ? channels.find(c => c.id === detail)?.title : null
  return {
    id: n, video_id: v.id, title: v.title, channel_id: v.channel_id, channel: v.channel, thumbnail: v.thumbnail, at,
    updated: outcome === 'none' ? null : new Date(Date.parse(at) + watched * 1000).toISOString().replace('.000Z', '+00:00'),
    source, detail, detail_title: named ?? null, rank, length: v.duration, watched: outcome === 'none' ? 0 : watched, position: outcome === 'none' ? null : watched, outcome,
  }
}

const hoursBefore = (h: number) => new Date(Date.UTC(2026, 10, 9, 11) - h * 3_600_000).toISOString().replace('.000Z', '+00:00')

export const plays: Play[] = playSpecs.map((spec, i) => makePlay(playSpecs.length - i, spec, hoursBefore(i * 5)))

/** Enough plays for several pages: the eight above, again and again, an hour apart. */
export const manyPlays: Play[] = Array.from({ length: 130 }, (_, i) => makePlay(130 - i, playSpecs[i % playSpecs.length], hoursBefore(i)))

export const playSummary: PlaySummary = {
  since: '2026-10-10T12:00:00+00:00', days: 30, plays: 46, seconds: 31_420, videos: 29,
  outcomes: { none: 3, short: 9, partial: 14, full: 20 },
  sources: { home: { plays: 18, full: 10 }, continue: { plays: 9, full: 6 }, up_next: { plays: 11, full: 3 }, search: { plays: 4, full: 1 }, channel: { plays: 3, full: 0 }, link: { plays: 1, full: 0 } },
  channel_views: { rail: 7, channels: 3, watch: 4, home: 2 },
}

export const playSummaryEmpty: PlaySummary = { ...playSummary, plays: 0, seconds: 0, videos: 0, outcomes: { none: 0, short: 0, partial: 0, full: 0 }, sources: {}, channel_views: {} }

export const channelVisits: ChannelVisit[] = [
  { id: 4, channel_id: 'UCworkshop00000000000001', title: 'Workshop Notes', thumbnail: null, at: hoursBefore(1), source: 'watch', detail: 'wo000000000', detail_title: 'Building a bird box' },
  { id: 3, channel_id: 'UCnightsky00000000000002', title: 'Night Sky', thumbnail: null, at: hoursBefore(8), source: 'rail', detail: null, detail_title: null },
  { id: 2, channel_id: 'UCcoasts0000000000000004', title: 'Rivers and Coasts', thumbnail: null, at: hoursBefore(20), source: 'channels', detail: null, detail_title: null },
  { id: 1, channel_id: 'UCgone000000000000000009', title: null, thumbnail: null, at: hoursBefore(30), source: 'link', detail: null, detail_title: null },
]

// Plex (src/tubes/plex.py): a server with a film library and a TV library, a few titles in each, and one followed film as a video.
export const plexSections: PlexSection[] = [
  { key: '1', title: 'Films', type: 'movie', locations: ['/films'] },
  { key: '2', title: 'TV shows', type: 'show', locations: ['/tv'] },
]
export const plexStatus: PlexStatus = { configured: true, reachable: true, version: '1.43.5', error: null, sections: plexSections }
export const plexGenres: PlexChoice[] = [{ key: '1', title: 'Animation' }, { key: '2', title: 'Drama' }, { key: '3', title: 'Family' }]
export const plexRatings: PlexChoice[] = [{ key: 'gb/U', title: 'gb/U' }, { key: 'gb/PG', title: 'gb/PG' }, { key: 'gb/15', title: 'gb/15' }]
const plexTitle = (key: number, title: string, year: number, rating: string, genres: string[], hue: number, type: 'movie' | 'show' = 'movie', episodes: number | null = null) =>
  ({ key: String(key), type, title, year, thumb: tile(hue, title), summary: `All about ${title}.`, content_rating: rating, episodes, section: type === 'movie' ? '1' : '2', genres })
export const plexTitles = [
  plexTitle(101, 'Harbour Lights', 2023, 'gb/U', ['1', '3'], 20),
  plexTitle(102, 'The Paper Kite', 2021, 'gb/U', ['1'], 60),
  plexTitle(103, 'Dark Harbour', 2019, 'gb/15', ['2'], 250),
  plexTitle(104, 'Small Boats', 2024, 'gb/PG', ['3'], 170),
  plexTitle(200, 'The Lighthouse Keepers', 2018, 'gb/U', ['1', '3'], 300, 'show', 154),
  plexTitle(210, 'Night Ferry', 2022, 'gb/15', ['2'], 210, 'show', 12),
]
/** A Plex film followed into the library (found by the video handler, not in the lists, so other screens stay as they are). */
export const plexFilm: Video = {
  id: 'plex-101', platform: 'plex', channel_id: 'plex-films', channel: 'Films', title: 'Harbour Lights', published: '2023-09-21T00:00:00+00:00', duration: 5400,
  thumbnail: tile(20, 'Harbour Lights'), views: null, cache_state: null, cache_bytes: null, gone: null, expires: null, series: null, episode: null,
}

/** `GET /api/tag-stats`: three types, one with a value only one item has. */
export const tagStats: TagStats = {
  videos: 120,
  sources: { iplayer: 40, plex: 310 },
  types: [
    { type: 'genre', name: 'Genre', colour: 0, values: 12, items: 180, videos: 95, single: 0, sources: { iplayer: 30, plex: 150 }, top: [{ name: 'Drama', items: 40 }, { name: 'Comedy', items: 31 }] },
    { type: 'cast', name: 'Cast', colour: 1, values: 60, items: 120, videos: 70, single: 3, sources: { plex: 120 }, top: [{ name: 'Big Name', items: 9 }] },
    { type: 'rating', name: 'Rating', colour: 2, values: 0, items: 0, videos: 0, single: 0, sources: {}, top: [] },
  ],
}

export const tagStatsEmpty: TagStats = { videos: 120, sources: {}, types: [] }
