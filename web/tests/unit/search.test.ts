import { describe, expect, it } from 'vitest'
import { sinceFor, videosUrl } from '../../src/api'
import { languageName } from '../../src/watch/SearchScreen'

describe('search filters', () => {
  it('turns "how lately" into the time an upload must be at or after', () => {
    const now = new Date('2026-03-10T12:30:45.123Z')
    expect(sinceFor('day', now)).toBe('2026-03-09T12:30:45Z')
    expect(sinceFor('week', now)).toBe('2026-03-03T12:30:45Z')
    expect(sinceFor('year', now)).toBe('2025-03-10T12:30:45Z')
  })

  it('writes every narrowing into the request, and nothing for an empty one', () => {
    const url = new URL(videosUrl({ q: ' moon ', channel: 'c1', sort: 'views', length: 'short', kind: 'film', language: 'fr', watched: 'unseen', captions: true, hd: true, saved: true, when: 'week' }, undefined), 'http://x')
    const p = url.searchParams
    expect(Object.fromEntries(p)).toEqual({ q: 'moon', channel: 'c1', sort: 'views', length: 'short', kind: 'film', language: 'fr', watched: 'unseen', captions: 'true', hd: 'true', saved: 'true', since: expect.stringMatching(/Z$/), limit: expect.any(String) })
    expect([...new URL(videosUrl({ q: 'a', hd: false }, undefined), 'http://x').searchParams.keys()]).toEqual(['q', 'limit'])
  })

  it('names a language, or falls back to its code', () => {
    expect(languageName('fr')).toBe('French')
    expect(languageName('not a code')).toBe('not a code')
  })
})
