import { describe, expect, it } from 'vitest'
import { narrowChannels } from '../../src/watch/Narrow'

const ch = (title: string, over: object = {}) => ({ title, handle: null as string | null, platform: 'youtube', videos: 1, latest: null as string | null, ...over })

describe('narrowChannels', () => {
  const cs = [ch('Beta', { videos: 5, latest: '2026-01-01' }), ch('alpha', { handle: '@first', videos: 9, platform: 'plex', latest: '2026-03-01' }), ch('Gamma', { videos: 2 }), ch('Delta', { videos: 1 })]
  it('keeps the library order unless one is asked for', () => expect(narrowChannels(cs, '', {}).map(c => c.title)).toEqual(['Beta', 'alpha', 'Gamma', 'Delta']))
  it('orders by name, most videos or latest upload (none last)', () => {
    expect(narrowChannels(cs, '', { sort: 'name' }).map(c => c.title)).toEqual(['alpha', 'Beta', 'Delta', 'Gamma'])
    expect(narrowChannels(cs, '', { sort: 'videos' }).map(c => c.title)).toEqual(['alpha', 'Beta', 'Gamma', 'Delta'])
    expect(narrowChannels(cs, '', { sort: 'fewest' }).map(c => c.title)).toEqual(['Delta', 'Gamma', 'Beta', 'alpha'])
    expect(narrowChannels(cs, '', { sort: 'latest' }).map(c => c.title)).toEqual(['alpha', 'Beta', 'Gamma', 'Delta'])
  })
  it('matches every word in the name or handle, from the source asked for', () => {
    expect(narrowChannels(cs, 'first alp', {}).map(c => c.title)).toEqual(['alpha'])
    expect(narrowChannels(cs, 'alpha', { source: 'youtube' })).toEqual([])
    expect(narrowChannels(cs, 'a', { source: 'plex' }).map(c => c.title)).toEqual(['alpha'])
  })
})
