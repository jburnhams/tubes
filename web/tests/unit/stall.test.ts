import { describe, expect, it } from 'vitest'
import { streams } from '../../src/mocks/fixtures'
import { statsOf } from '../../src/watch/WatchScreen'
import { MAX_RECOVERIES, StallWatch, STALL_MS, copyAhead, playbackOf, verdictOf } from '../../src/watch/stall'

const sample = (time: number, now: number, over: { paused?: boolean; ended?: boolean } = {}) => ({ time, now, paused: false, ended: false, ...over })

describe('StallWatch', () => {
  it('counts how long the playhead has stood still while playing', () => {
    const w = new StallWatch()
    expect(w.observe(sample(10, 0))).toBe(0)           // the first reading has nothing to compare with
    expect(w.observe(sample(11, 1000))).toBe(0)        // moving
    expect(w.observe(sample(11, 2000))).toBe(0)        // stopped now
    expect(w.observe(sample(11, 5000))).toBe(3000)
    expect(w.observe(sample(11.01, 6000))).toBe(4000)  // a hair of movement is not movement
    expect(w.observe(sample(12, 7000))).toBe(0)        // it carried on
  })

  it('does not count a pause or the end, and forgets after a reset', () => {
    const w = new StallWatch()
    w.observe(sample(5, 0))
    w.observe(sample(5, 1000))
    expect(w.observe(sample(5, 9000, { paused: true }))).toBe(0)
    expect(w.observe(sample(5, 9500, { ended: true }))).toBe(0)
    w.observe(sample(5, 10_000))
    expect(w.observe(sample(5, 12_000))).toBe(2000)
    w.reset()
    expect(w.observe(sample(5, 20_000))).toBe(0)
  })
})

describe('verdictOf', () => {
  const copy = { seconds: 40, complete: false }
  it('is a stall only with the copy ahead of the playhead for long enough', () => {
    expect(verdictOf(0, 10, copy)).toBe('moving')
    expect(verdictOf(1000, 10, copy)).toBe('moving')
    expect(verdictOf(3000, 10, copy)).toBe('buffering')
    expect(verdictOf(STALL_MS, 10, copy)).toBe('stalled')
    expect(verdictOf(STALL_MS * 3, 10, { seconds: 10, complete: true })).toBe('stalled')   // a whole copy is always ahead
  })
  it('is waiting for the download when the playhead is at the end of what is fetched', () => {
    expect(copyAhead({ seconds: 11, complete: false }, 10)).toBe(false)
    expect(verdictOf(STALL_MS * 3, 10, { seconds: 11, complete: false })).toBe('waiting')
  })
})

describe('playbackOf', () => {
  const nb = ' '
  const prefetched = { ...streams.playable, seconds: 24 }        // the play found a 24 s start here
  const fresh = { ...streams.fetching }                          // the play found nothing
  it('walks from the prefetched start to the whole copy', () => {
    const now = { ...prefetched, seconds: 90 }
    expect(playbackOf(prefetched, now, 5, 'moving', 0)).toBe('Playing the prefetched start, downloading the rest')
    expect(playbackOf(prefetched, now, 23, 'moving', 0)).toBe('Moving on from the prefetched start')
    expect(playbackOf(prefetched, now, 40, 'moving', 0)).toBe('Playing while it downloads')
    expect(playbackOf(fresh, { ...fresh, seconds: 30 }, 3, 'moving', 0)).toBe('Playing while it downloads')
    expect(playbackOf(streams.ready, streams.ready, 3, 'moving', 0)).toBe('Playing the saved copy')
  })
  it('names a wait, a stall and the rebuilds', () => {
    expect(playbackOf(prefetched, prefetched, 24, 'waiting', 0)).toBe('Waiting for the download to catch up')
    expect(playbackOf(prefetched, prefetched, 24, 'buffering', 0)).toBe('Buffering')
    expect(playbackOf(prefetched, prefetched, 24, 'stalled', MAX_RECOVERIES)).toBe(`Stalled: stopped trying (rebuilt 5${nb}times)`)
    expect(playbackOf(prefetched, prefetched, 24, 'stalled', 1)).toBe(`Stalled: reconnecting (rebuilt 1${nb}time)`)
    expect(playbackOf(prefetched, { ...prefetched, seconds: 90 }, 40, 'moving', 2)).toBe(`Playing while it downloads (rebuilt 2${nb}times)`)
  })
  it('heads the stats panel as a live row', () => {
    const rows = statsOf('youtube', streams.ready, streams.ready, 606, 'Playing the saved copy')
    expect(rows[0]).toEqual({ label: 'Playback', value: 'Playing the saved copy', live: true })
    expect(statsOf('youtube', streams.ready, streams.ready, 606)).toHaveLength(rows.length - 1)
  })
})
