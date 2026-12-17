import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { createQueryClient } from 'strata-react'
import { keys } from '../../src/api'
import { tagStats } from '../../src/mocks/fixtures'
import { tagStatsError, tagStatsNone } from '../../src/mocks/handlers'
import { openApp, screen, within } from '../utils/render'
import { server } from '../utils/server'

describe('Tags (admin)', () => {
  it('says what the tags amount to and shows each type', async () => {
    const { user, router } = openApp('/admin/system')
    await user.click(await screen.findByRole('link', { name: /^Tags/ }))
    expect(router.state.location.pathname).toBe('/admin/tags')
    expect(await screen.findByText(/^72\stag values in 3\stypes, 40 from iplayer, 310 from plex\./)).toBeInTheDocument()
    const table = screen.getByRole('grid', { name: 'Tags by type' })
    expect(within(table).getAllByRole('row')).toHaveLength(1 + tagStats.types.length)
    expect(within(table).getByText('Drama (40), Comedy (31)')).toBeInTheDocument()
    expect(within(table).getByText('plex 120')).toBeInTheDocument()
  })

  it('says how to make tags when there are none', async () => {
    server.use(tagStatsNone)
    openApp('/admin/tags')
    expect(await screen.findByText(/^There are no tags yet\./)).toBeInTheDocument()
    expect(screen.getByText('No tags yet')).toBeInTheDocument()
  })

  it('keeps the last counts when the server stops answering', async () => {
    vi.useFakeTimers({ now: Date.UTC(2026, 10, 9, 9, 0), shouldAdvanceTime: true })
    onTestFinished(() => { vi.useRealTimers() })
    const client = createQueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(keys.tagStats, tagStats, { updatedAt: Date.UTC(2026, 10, 9, 8, 50) })
    server.use(tagStatsError)
    openApp('/admin/tags', { client })
    expect(await screen.findByText(/These counts are from 08:50\./)).toBeInTheDocument()
    expect(screen.getByRole('grid', { name: 'Tags by type' })).toBeInTheDocument()
  })
})
