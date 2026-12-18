// The one question: "Can I watch this now?" Laid out as the old Tubes watch page: the player, the
// title, the channel, a grey box with the views, age and how much of the video is on this server,
// and Similar and Up next beside it (below it on a narrow screen).
//
// Opening the page is the play: it records the play and starts the fetch unless the video is already
// in the cache (POST /play). The server writes the copy as HLS while it downloads, so the player
// starts as soon as the first few seconds are on disk (`playable`), usually two or three seconds,
// and follows the copy as it grows. Until then the frame says what is happening; if the fetch fails
// it says why, with Fetch again. The play is a useLoad keyed on the video with gcTime 0: a query,
// not an effect, so React's double-mount in development does not record two plays, and leaving and
// coming back records a new one. The stream status is polled each second until the copy is whole or failed.
// A failed fetch reports the video as missing (missing.ts); when YouTube no longer has it, the frame
// and the details say so rather than leaving the reason to yt-dlp's wording.
//
// The play is kept with where it was started from (the list the link was in, from.tsx), and the player
// reports how much of it is seen as it goes (progress.ts), which is what Continue watching and later
// suggestions are made from. A video part watched lately picks up where it stopped, if that part is
// already on the server, with Start over beside the picture for a few seconds. Up next offers the part
// watched videos first, then a shuffle of the library. Every so many minutes of playing, a break may pause it
// and show another page over the picture until that page says it is done (break.tsx, Admin > Settings > Breaks);
// Break now under the player takes the next one at once, and counts down the playing time to it.
// A player that stands still with the copy ahead of it is rebuilt from where it stood, and its stats panel says what it is doing (stall.ts).
// Every video plays at the same loudness: the server measures each copy (src/tubes/loudness.py, again as a copy being fetched doubles)
// and the stream status carries the gain, which the player applies so 100% is that level; the status is polled until the measurement is
// final, so a copy that has just arrived whole still gets its last gain. Louder beside the volume goes on to 200%.
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { Button, DataView, TagLozenge, describeHttpError, format, HttpError, type Load, type MediaHeading, type MediaNext, type MediaSpanData, type MediaStat, MediaPlayer, type PlayerWarningEvent, type SpanOutcome, useAsyncAction, useLoad, usePlayerWarnings } from 'strata-react'
import { api, describeError, keys, paths, withBase, type Channel, type Segment, type SegmentKind, type Segments, type Stream, type TagOut, type Video, type VideoDetail } from '../api'
import { attachStream, startingAt } from '../player'
import { decodes } from '../decodes'
import { Avatar, RowsSkeleton, VideoRow, useChannelsById } from './cards'
import { countFor, iplayerText, runningTime, viewsAndAge } from './format'
import { FromHere, fromState, useArrivedFrom } from './from'
import { Seen, useWatchReport } from './progress'
import { BreakFrame, useBreak } from './break'
import { reportMissing, useHidden } from './missing'
import { spanKindsOf, spansOf } from './skip'
import { trouble } from './Shown'
import { tagPath } from './TagsScreen'
import { BACK_UP, MAX_RECOVERIES, playbackOf, useStallWatch } from './stall'

/** How often the copy's progress is read while it is still arriving. */
export const POLL_MS = 1000
/** How many videos Up next offers. */
export const UP_NEXT = 12
/** How many similar videos the Similar list offers. */
export const SIMILAR = 6

/** Polling stops once the copy is whole and its loudness measured (the last measurement sets the final gain), or the fetch has failed. */
export const settled = (s: Stream | undefined) => !!s && ((s.complete && s.loudness.final) || s.state === 'failed')

/** How far past 100% the volume goes, behind the player's Louder toggle. */
export const BOOST = 200

/** What was done to the sound so every video plays as loud, in words. */
export function soundText(l: Stream['loudness']): string {
  if (l.gain === null) return l.final ? 'As it is' : 'Being measured'
  const db = Math.round(20 * Math.log10(l.gain) * 10) / 10
  const so = l.final ? '' : ' so far'
  if (Math.abs(db) < 0.5) return `As it is: already at the usual level${so}`
  return `${db > 0 ? 'Raised' : 'Lowered'} ${Math.abs(db).toFixed(1)}\u00a0dB to the usual level${so}`
}

const PLATFORMS: Record<VideoDetail['platform'], string> = { youtube: 'YouTube', iplayer: 'iPlayer', plex: 'Plex' }

/** A figure with a minus sign, not a hyphen, and one decimal. */
const signed = (n: number) => `${n < 0 ? '\u2212' : ''}${format.decimal(Math.abs(n))}`

/** Tubes' own lines on the player's stats panel (strata-react's MediaPlayer `stats`, after what the browser measures): where the video
 *  came from and whether this play found it on the server already (`started`, the play's answer: ready means the copy was here, a fetch
 *  with segments means its prefetched start was), how much of it is saved, the formats fetched, and the copy's measured loudness. */
export function statsOf(platform: VideoDetail['platform'], started: Stream, s: Stream, duration: number | null, playback?: string): MediaStat[] {
  const from = started.state === 'ready' ? 'saved here' : started.segments > 0 ? 'start prefetched here' : 'fetched now'
  const how = s.complete ? 'whole' : duration ? `${runningTime(s.seconds)} of ${runningTime(duration)}` : `${runningTime(s.seconds)} so far`
  const l = s.loudness
  const loud = l.integrated === null
    ? soundText(l)
    : `${signed(l.integrated)}\u00a0LUFS${l.peak === null ? '' : `, peak ${signed(l.peak)}\u00a0dBFS`}${l.final ? '' : ' so far'}`
  return [
    ...(playback ? [{ label: 'Playback', value: playback, live: true }] : []),
    { label: 'Source', value: `${PLATFORMS[platform]}, ${from}` },
    { label: 'Saved', value: `${format.bytes(s.bytes)}, ${how}` },
    ...(s.formats ? [{ label: 'Quality', value: s.formats }] : []),
    { label: 'Loudness', value: loud },
  ]
}

/** What the frame says while the first seconds are on their way. */
export function waitingText(s: Stream): string {
  if (s.state === 'none') return 'Asking for the video…'
  return s.formats ? `Fetching ${s.formats}. It starts in a moment.` : 'Finding the best copy to fetch…'
}

/** How much of the video is on this server, in words. */
export function savedText(s: Stream, duration: number | null): string {
  if (s.complete) return 'Saved on this server'
  if (s.state === 'failed' || s.state === 'none') return 'Not saved'
  return duration ? `Fetching: ${runningTime(s.seconds)} of ${runningTime(duration)} so far` : `Fetching: ${runningTime(s.seconds)} so far`
}

/** Where a play picks up: where the last one stopped, when the server says there is such a place and that part of the copy is here already
 *  (a copy being fetched again would make the player wait for it). 0 is the beginning. */
export function startAt(resume: number | null, s: Stream): number {
  if (!resume) return 0
  return s.complete || s.seconds >= resume + RESUME_MARGIN ? resume : 0
}

/** Seconds of the copy wanted past the place a play picks up, so it does not start on the last segment there is. */
export const RESUME_MARGIN = 10

/** The player: strata-react's `MediaPlayer` (its own controls on a desktop, the browser's on a touch screen), playing the stream through
 *  the HLS engine (player.ts), `growing` while the copy is still being fetched so playback that catches up waits and carries on, and
 *  saying a failure with Try again. The parts that can be skipped are its `spans` (skip.ts): drawn on the seek bar, an "ask" part offers
 *  Skip over the picture, an "auto" part is skipped (or muted) as it starts with Undo; a part skipped counts as seen. It reports how much
 *  is seen against `playId` (progress.ts), from the <video> inside it (MediaPlayer hands out its state, not its element). `start` is where
 *  it picks up, with "Picked up at" and Start over over the picture for a few seconds. `heading` is the title and channel the player draws
 *  across the top of the picture while it is paused or the pointer moves (strata-react #329). `gain` is the copy's loudness normalisation
 *  (src/tubes/loudness.py): 100% on the player's volume is the same loudness for every video, the player glides to each new gain as a
 *  copy being fetched is measured again, and Louder takes it on to BOOST percent. `stats` are Tubes' lines on the player's stats panel,
 *  shown with the heading (strata-react #414: resolution, frame rate, dropped frames, codecs, bitrate and the gain are measured there). */
export function Player({ src, title, heading, next, segments, kinds, length, growing, playId, start, warning, gain, platform, started, copy, recoveries = 0, onRecover, onGaveUp, seen }: { src: string; title: string; heading?: MediaHeading; next?: MediaNext; segments: Segment[]; kinds: SegmentKind[]; length: number | null; growing?: string; playId: number; start: number; warning?: PlayerWarningEvent; gain?: number | null; platform: VideoDetail['platform']; started: Stream; copy: Stream; recoveries?: number; onRecover: (time: number, saw: { buffered: [number, number][]; readyState: number }) => void; onGaveUp: (time: number) => void; seen: Seen }) {
  const box = useRef<HTMLDivElement>(null)
  // The <video> as a ref for the progress report, read when its effect runs (the player is in the page by then).
  const element = useMemo(() => ({ get current() { return box.current!.querySelector('video')! } }), [])
  useWatchReport(element, playId, seen)
  // Stuck with the copy ahead of the playhead: Stage rebuilds this player (a new `key`) starting just before the place (stall.ts).
  const video = useCallback(() => box.current!.querySelector('video'), [])
  const { time, verdict } = useStallWatch(video, copy, recoveries, onRecover)
  const gaveUp = verdict === 'stalled' && recoveries >= MAX_RECOVERIES
  useEffect(() => { if (gaveUp) onGaveUp(time) }, [gaveUp, onGaveUp, time])
  const stats = useMemo(() => statsOf(platform, started, copy, length, playbackOf(started, copy, time, verdict, recoveries)), [platform, started, copy, length, time, verdict, recoveries])
  const [from] = useState(start)                              // the first answer's: a later stream status does not move the picture
  const attach = useMemo(() => startingAt(attachStream, from), [from])
  const [picked, setPicked] = useState(from > 0 && recoveries === 0)      // a rebuilt player carries on without saying so
  useEffect(() => {
    if (!picked) return
    const timer = setTimeout(() => setPicked(false), PICKED_MS)
    return () => clearTimeout(timer)
  }, [picked])
  const spans = useMemo(() => spansOf(segments, kinds), [segments, kinds])
  const spanKinds = useMemo(() => spanKindsOf(kinds), [kinds])
  const onSpan = useCallback((s: MediaSpanData, what: SpanOutcome) => { if (what === 'skipped') seen.mark(s.start, s.end) }, [seen])
  const breakLoad = useLoad({ queryKey: keys.break, queryFn: api.break })    // no break (not an error) until it answers, or if it fails
  const breakNow = breakLoad.status === 'ready' ? breakLoad.data : undefined
  const pause = useBreak(element, breakNow)
  return (
    <div ref={box}>
      <MediaPlayer kind="video" label={title} sources={[{ src, title, duration: length ?? undefined }]} attach={attach} autoPlay growing={growing !== undefined ? { status: growing } : undefined}
        spans={spans} spanKinds={spanKinds} onSpan={onSpan} warning={warning} gain={gain} boost={BOOST} heading={pause.due && breakNow?.url ? undefined : heading} next={pause.due && breakNow?.url ? undefined : next} stats={pause.due && breakNow?.url ? undefined : stats}
        status={breakNow?.url && !pause.due ? <Button variant="ghost" size="sm" onClick={pause.start}>Break now · next in <span className="tabular-nums">{runningTime(pause.left)}</span></Button> : undefined}
        overlay={media => pause.due && breakNow?.url ? <BreakFrame url={breakNow.url} limitMinutes={breakNow.limit_minutes} onDone={pause.end} /> : picked && (
          <p role="status" className="absolute bottom-3 left-3 flex items-center gap-2 rounded-overlay border border-border bg-background px-3 py-1 type-body-sm text-foreground shadow-overlay">
            Picked up at {runningTime(from)}
            <Button variant="ghost" size="sm" onClick={() => { setPicked(false); media.seek(0) }}>Start over</Button>
          </p>
        )} />
    </div>
  )
}

/** What the player draws over the picture: the title, and the channel with its picture, leading to the channel's page as a visit from
 *  this video (as the channel link under the player does). */
export function headingOf(v: VideoDetail, channel: Channel | undefined): MediaHeading {
  return { title: v.title, subtitle: v.channel ?? channel?.title, subtitleTo: `/channels/${encodeURIComponent(v.channel_id)}`, state: fromState({ source: 'watch', detail: v.id }), avatar: channel?.thumbnail ?? null }
}

/** Until the parts to skip are read: the same empty lists every render, so the player's spans stay put. */
const NONE: Segment[] = [], NO_KINDS: SegmentKind[] = []

/** How long "Picked up at" stays, with its Start over. */
export const PICKED_MS = 8000

/** Why the skippable parts are not known, or '' when they are (or are still being asked for): the read failed, or the server could not ask
 *  their source just now (it still sends what it had). */
export function skipTrouble(load: Load<Segments>): string {
  if (load.status === 'error') return `The parts to skip could not be read: ${load.message}`
  if (load.status === 'ready' && load.data.error) return `The parts to skip could not be looked up: ${load.data.error}`
  return ''
}

function Frame({ children }: { children: ReactNode }) {
  return <div className="grid aspect-video w-full place-items-center rounded-tube bg-tube-screen p-6 text-center text-tube-on-screen">{children}</div>
}

function Stage({ v }: { v: VideoDetail }) {
  const queryClient = useQueryClient()
  const byId = useChannelsById()
  const channel = byId.get(v.channel_id)
  const from = useArrivedFrom()
  // A Plex file is fetched as the browser can play it: the play says what it decodes, and the answer names the copy to stream (`copy`).
  const play = useLoad({ queryKey: keys.play(v.id), queryFn: async () => api.play(v.id, from, v.platform === 'plex' ? await decodes() : undefined), staleTime: Infinity, gcTime: 0, describeError })
  const copy = (play.status === 'ready' && play.data.copy) || v.id
  const stream = useLoad({
    queryKey: keys.stream(copy), queryFn: () => api.stream(copy), enabled: play.status === 'ready',
    refetchInterval: q => (settled(q.state.data) ? false : POLL_MS),
  })
  const again = useAsyncAction(async () => {
    await queryClient.resetQueries({ queryKey: keys.play(v.id) })
    await queryClient.invalidateQueries({ queryKey: keys.stream(copy) })
  }, { describeError })
  const skips = useLoad({ queryKey: keys.segments(v.id), queryFn: () => api.segments(v.id), staleTime: Infinity })   // what can be skipped: nothing (not an error) until it answers
  const skipMessage = skipTrouble(skips)
  const { warning, warn } = usePlayerWarnings()
  const skipReadFailed = skips.status === 'error'
  useEffect(() => {
    if (!skipMessage) return
    warn({
      title: skipMessage,
      description: 'The video plays as it is.',
      action: skipReadFailed ? { label: 'Try again', onPress: () => { void queryClient.refetchQueries({ queryKey: keys.segments(v.id), exact: true }) } } : undefined,
    })
  }, [skipMessage, skipReadFailed, warn, queryClient, v.id])
  const started = play.status === 'ready' ? play.data : undefined
  const s = !started ? undefined : stream.status === 'ready' ? stream.data : started
  // A stalled player is rebuilt from just before where it stood (stall.ts): `n` rebuilds so far, `at` the place (null before the first).
  const seen = useMemo(() => new Seen(), [started?.play_id])   // one count per play, kept across rebuilds of the player
  const [rebuilt, setRebuilt] = useState<{ n: number; at: number | null }>({ n: 0, at: null })
  const recover = useCallback((time: number, saw: { buffered: [number, number][]; readyState: number }) => {
    setRebuilt(r => ({ n: r.n + 1, at: Math.max(0, time - BACK_UP) }))
    void api.stall(copy, { position: time, buffered: saw.buffered, ready_state: saw.readyState, seconds: s!.seconds, complete: s!.complete, attempt: rebuilt.n + 1 }).catch(() => undefined)
    void queryClient.invalidateQueries({ queryKey: keys.stream(copy) })
  }, [queryClient, copy, rebuilt.n, s])
  const gaveUp = useCallback((time: number) => warn({
    title: 'Playback keeps stalling',
    description: 'The video is on this server but the player cannot carry on from here.',
    action: { label: 'Try again', onPress: () => setRebuilt({ n: 0, at: Math.max(0, time - BACK_UP) }) },
  }), [warn])
  const failed = s?.state === 'failed'
  useEffect(() => { if (failed) reportMissing(v.id) }, [failed, v.id])
  // A fetch that worked tells the server the video is there after all (it clears `gone`): read the video again so this page agrees.
  const whole = !!s?.complete
  useEffect(() => { if (whole && v.gone) void queryClient.invalidateQueries({ queryKey: keys.video(v.id) }) }, [whole, v.gone, v.id, queryClient])
  const hidden = useHidden()
  const gone = !!v.gone || hidden.has(v.id)
  const next = useNextChoices(v.id)

  return (
    <div className="grid content-start gap-3">
      {play.status === 'error' ? (
        <Frame><div role="alert" className="grid justify-items-center gap-2"><p className="text-tube-lg font-medium">This video cannot start now</p><p className="text-tube-sm opacity-80">{play.message}</p></div></Frame>
      ) : !s ? (
        <Frame><p role="status" className="text-tube-base opacity-80">Asking for the video…</p></Frame>
      ) : s.state === 'failed' ? (
        <Frame>
          <div className="grid justify-items-center gap-3">
            <p className="text-tube-lg font-medium">{gone ? 'This video is no longer on YouTube' : 'This video could not be fetched'}</p>
            <p className="text-tube-sm opacity-80">{gone ? 'It was removed or made private, and there is no copy on this server.' : (s.error ?? 'The fetch stopped without saying why.')}</p>
            {/* Resetting the play puts the frame back to "Asking for the video…" at once, so the button needs no pending state. */}
            <button type="button" onClick={() => void again.run()} className="h-9 rounded-full bg-tube-on-screen px-4 text-tube-sm font-medium text-tube-screen hover:opacity-85">Fetch again</button>
          </div>
        </Frame>
      ) : s.playable ? (
        <Player key={rebuilt.n} src={withBase(paths.playlist(copy))} title={v.title} heading={headingOf(v, channel)} next={next} segments={skips.status === 'ready' ? skips.data.segments : NONE} kinds={skips.status === 'ready' ? skips.data.categories : NO_KINDS} length={v.duration}
          growing={s.complete ? undefined : savedText(s, v.duration)} playId={started!.play_id} start={rebuilt.at ?? startAt(started!.resume, s)}
          warning={warning} gain={s.loudness.gain} platform={v.platform} started={started!} copy={s} recoveries={rebuilt.n} onRecover={recover} onGaveUp={gaveUp} seen={seen} />
      ) : (
        <Frame><p role="status" className="text-tube-base opacity-80">{waitingText(s)}</p></Frame>
      )}

      <h1 className="text-tube-lg font-bold">{v.title}</h1>
      <Link to={`/channels/${encodeURIComponent(v.channel_id)}`} state={fromState({ source: 'watch', detail: v.id })} className="flex w-fit items-center gap-3">
        <Avatar channel={channel} name={v.channel} size="size-10" />
        <span className="grid">
          <span className="text-tube-base font-medium">{v.channel ?? channel?.title ?? 'Channel'}</span>
          {channel && <span className="text-tube-xs text-tube-quiet">{countFor(channel)}</span>}
        </span>
      </Link>
      <Tags tags={v.tags} />
      <dl className="grid gap-1 rounded-tube bg-tube-chip p-3 text-tube-sm">
        <div className="font-medium"><dt className="sr-only">Views and age</dt><dd>{viewsAndAge(v)}</dd></div>
        <div className="flex gap-2"><dt className="text-tube-quiet">Length</dt><dd className="tabular-nums">{runningTime(v.duration)}</dd></div>
        {gone && v.platform !== 'iplayer' && <div className="flex gap-2"><dt className="text-tube-quiet">On YouTube</dt><dd>No longer there (removed or made private)</dd></div>}
        {v.platform === 'iplayer' && <div className="flex gap-2"><dt className="text-tube-quiet">On iPlayer</dt><dd>{iplayerText(v)}</dd></div>}
        {s && (
          <>
            <div className="flex gap-2"><dt className="text-tube-quiet">Copy</dt><dd className="tabular-nums">{savedText(s, v.duration)}</dd></div>
            <div className="flex gap-2"><dt className="text-tube-quiet">Quality</dt><dd>{s.formats ?? 'Chosen when the fetch starts'}</dd></div>
            <div className="flex gap-2"><dt className="text-tube-quiet">Sound</dt><dd>{soundText(s.loudness)}</dd></div>
            <div className="flex gap-2"><dt className="text-tube-quiet">Played here</dt><dd className="tabular-nums">{s.plays === 1 ? 'once' : `${s.plays} times`}</dd></div>
          </>
        )}
      </dl>
      <Description text={v.description} tagline={v.tagline} />
    </div>
  )
}

/** The video's curated tags as lozenges coloured by their type, each a link to that tag's page; a type can have several values. Nothing when it has none. */
export function Tags({ tags }: { tags?: TagOut[] }) {
  const types = useLoad({ queryKey: keys.tagTypes, queryFn: api.tagTypes })
  if (!tags?.length) return null
  const names = new Map(types.status === 'ready' ? types.data.map(t => [t.type, t.name]) : [])
  return (
    <ul aria-label="Tags" className="flex flex-wrap gap-2">
      {tags.map(t => <li key={`${t.type}:${t.key}`}><TagLozenge name={t.name} slot={t.colour} type={names.get(t.type) ?? t.type} to={tagPath(t.type, t.key)} /></li>)}
    </ul>
  )
}

/** What the source says the video is (a synopsis, a description): its tagline over it, the first lines until Show more. Nothing when there is none. */
export function Description({ text, tagline }: { text?: string | null; tagline?: string | null }) {
  const [open, setOpen] = useState(false)
  const body = text?.trim()
  if (!body && !tagline) return null
  const long = (body?.length ?? 0) > 280 || (body?.split('\n').length ?? 0) > 4
  return (
    <section aria-label="Description" className="grid gap-1 text-tube-sm">
      {tagline && <p className="font-medium italic">{tagline}</p>}
      {body && <p className={`whitespace-pre-line ${open || !long ? '' : 'line-clamp-4'}`}>{body}</p>}
      {long && <button type="button" className="w-fit font-medium text-tube-quiet" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Show less' : 'Show more'}</button>}
    </section>
  )
}

/** Up next: the part-watched videos first (not this one), then the shuffle, each video once. */
export function upNext(current: string, unfinished: Video[], shuffled: Video[]): Video[] {
  const seen = new Set([current])
  return [...unfinished, ...shuffled].filter(v => !seen.has(v.id) && (seen.add(v.id), true))
}

/** What the player offers when this video ends: the same list the Up next column shows (the reads are shared by their keys), as the player's
 *  `next` grid. Choosing one opens its watch page as a play from Up next beside this video, with its place in the list. Nothing is offered
 *  until the list is read, or when it is empty, so a failed read only leaves the grid out. */
export function useNextChoices(current: string): MediaNext | undefined {
  const navigate = useNavigate()
  const byId = useChannelsById()
  const shuffled = useLoad({ queryKey: keys.shuffle, queryFn: () => api.shuffle(UP_NEXT) })
  const unfinished = useLoad({ queryKey: keys.continueWatching, queryFn: () => api.continueWatching() })
  const hidden = useHidden()                                           // a video the thumbnail check just found missing leaves the grid as it leaves the column
  // Only once the shuffle is read, as the column beside the player shows it: while it loads or failed, the grid is not offered either.
  const list = useMemo(() => shuffled.status !== 'ready' ? [] : upNext(current, unfinished.status === 'ready' ? unfinished.data : [], shuffled.data).filter(o => !hidden.has(o.id)), [current, unfinished, shuffled, hidden])
  return useMemo(() => list.length === 0 ? undefined : {
    choices: list.map(o => ({ id: o.id, title: o.title, subtitle: o.channel ?? byId.get(o.channel_id)?.title, image: o.thumbnail ?? undefined })),
    onChoose: c => void navigate(`/watch/${encodeURIComponent(c.id)}`, { state: fromState({ source: 'up_next', detail: current }, list.findIndex(o => o.id === c.id)) }),
  }, [list, byId, navigate, current])
}

function UpNext({ current }: { current: string }) {
  const load = useLoad({ queryKey: keys.shuffle, queryFn: () => api.shuffle(UP_NEXT) })
  const unfinished = useLoad({ queryKey: keys.continueWatching, queryFn: () => api.continueWatching() })
  const byId = useChannelsById()
  const first = unfinished.status === 'ready' ? unfinished.data : []          // a failed read of these only leaves them out
  return (
    <section aria-labelledby="up-next" className="grid content-start gap-3">
      <h2 id="up-next" className="text-tube-base font-medium">Up next</h2>
      <FromHere source="up_next" detail={current}>
        <DataView error={trouble} state={load} skeleton={<RowsSkeleton rows={6} size="small" />} isEmpty={() => false} empty={null}>
          {vs => <ul aria-label="Up next" className="grid gap-3">{upNext(current, first, vs).map((o, i) => <VideoRow key={o.id} v={o} channel={byId.get(o.channel_id)} size="small" rank={i} />)}</ul>}
        </DataView>
      </FromHere>
    </section>
  )
}

/** Similar: videos that read like this one. Nothing at all (no heading either) until it has been embedded, while it loads, or if the read fails:
 *  Up next beside it is the page's one list, this only adds to it. */
function Similar({ current }: { current: string }) {
  const load = useLoad({ queryKey: keys.similar(current), queryFn: () => api.similar(current, SIMILAR) })
  const byId = useChannelsById()
  const hidden = useHidden()
  if (load.status !== 'ready') return null
  const list = load.data.filter(o => !hidden.has(o.id))
  if (list.length === 0) return null
  return (
    <section aria-labelledby="similar" className="grid content-start gap-3">
      <h2 id="similar" className="text-tube-base font-medium">Similar</h2>
      <FromHere source="similar" detail={current}>
        <ul aria-label="Similar" className="grid gap-3">{list.map((o, i) => <VideoRow key={o.id} v={o} channel={byId.get(o.channel_id)} size="small" rank={i} />)}</ul>
      </FromHere>
    </section>
  )
}

export function WatchScreen() {
  const { id = '' } = useParams()
  const video = useLoad({
    queryKey: keys.video(id), queryFn: () => api.video(id),
    describeError: e => (e instanceof HttpError && e.status === 404 ? 'The library has no such video. It may have been removed since the link was made.' : describeHttpError(e)),
  })
  return (
    <div className="mx-auto flex max-w-screen-2xl flex-col gap-6 xl:flex-row">
      <div className="min-w-0 flex-1">
      <DataView error={trouble} state={video} isEmpty={() => false} empty={null} skeleton={<div aria-hidden className="grid gap-3 motion-safe:animate-pulse"><div className="aspect-video rounded-tube bg-tube-chip" /><div className="h-6 w-2/3 rounded-tube-sm bg-tube-chip" /></div>}>
        {v => <Stage key={v.id} v={v} />}
      </DataView>
      </div>
      <div className="grid shrink-0 content-start gap-6 xl:w-96"><Similar current={id} /><UpNext current={id} /></div>
    </div>
  )
}

