import { describe, expect, it } from 'vitest'
import { groupMembers, videos } from '../../src/mocks/fixtures'
import { videosError, videosFrom, videosMeant } from '../../src/mocks/handlers'
import { openApp, screen, waitFor, within } from '../utils/render'
import { server } from '../utils/server'

describe('Search', () => {
  it('lists the titles with every word as rows', async () => {
    openApp('/search?q=bird%20box')
    expect(screen.getByRole('searchbox', { name: 'Search titles' })).toHaveValue('bird box')
    expect(screen.getByRole('heading', { level: 1, name: 'Search: bird box' })).toBeInTheDocument()
    const list = await screen.findByRole('list', { name: 'Videos matching “bird box”' })
    const row = within(list).getByRole('link', { name: /Building a bird box/ })
    expect(row).toHaveAttribute('href', '/watch/wo000000000')
    expect(row).toHaveTextContent('Workshop Notes')
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
  })

  it('names the channel from the channel list when the video does not', async () => {
    server.use(videosFrom([{ ...videos[0], channel: null }]))
    openApp('/search?q=bird')
    expect(await screen.findByRole('link', { name: /Building a bird box/ })).toHaveTextContent('Workshop Notes')
  })

  it('says which near words are listed too and offers the commoner spelling, keeping the filters', async () => {
    server.use(videosMeant(['vampirina', 'vampire'], 'vampirina'))
    openApp('/search?q=vamparina&sort=views')
    expect(await screen.findByText('Also showing results for “vampirina”, “vampire”')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'vampirina' })).toHaveAttribute('href', '/search?q=vampirina&sort=views')
  })

  it('names the near words with nothing to offer in their place', async () => {
    server.use(videosMeant(['vampirina'], null))
    openApp('/search?q=vamparina')
    expect(await screen.findByText('Also showing results for “vampirina”')).toBeInTheDocument()
    expect(screen.queryByText(/Did you mean/)).toBeNull()
  })

  it('says when nothing matches', async () => {
    openApp('/search?q=zebra')
    expect(await screen.findByText('No titles match')).toBeInTheDocument()
  })

  it('asks for words when there are none, and ignores an empty search', async () => {
    const { user, router } = openApp('/search')
    expect(screen.getByText('Search the titles')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(router.state.location.search).toBe('')
    await user.type(screen.getByRole('searchbox', { name: 'Search titles' }), '  moon  ')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(router.state.location.search).toBe('?q=moon')
    expect(await screen.findByRole('link', { name: /The Moon through binoculars/ })).toBeInTheDocument()
  })

  it('says the server could not answer', async () => {
    server.use(videosError)
    openApp('/search?q=moon')
    expect(await screen.findByRole('alert')).toHaveTextContent('The server could not answer (503)')
  })

  it('narrows to one group of videos (groups are still searchable, though they are tags now)', async () => {
    openApp('/search?q=a&group=3')
    const list = await screen.findByRole('list', { name: 'Videos matching “a”' })
    expect(within(list).getAllByRole('link').length).toBeLessThanOrEqual(groupMembers[3].length)
  })

  it('narrows by channel, order and the more filters, all held in the URL', async () => {
    const { user, router } = openApp('/search?q=a')
    const list = () => screen.findByRole('list', { name: 'Videos matching “a”' })
    const all = within(await list()).getAllByRole('link').length
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Channel' }), 'UCworkshop00000000000001')
    await waitFor(() => expect(router.state.location.search).toContain('channel='))
    expect(within(await list()).getAllByRole('link').length).toBeLessThan(all)
    await user.selectOptions(screen.getByRole('combobox', { name: 'Order' }), 'views')
    expect(router.state.location.search).toContain('sort=views')
    await user.click(screen.getByRole('button', { name: 'More filters' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Length' }), 'short')
    expect(await screen.findByText('No titles match')).toBeInTheDocument()   // the sample has none under four minutes
    expect(screen.getByRole('button', { name: 'More filters (1)', hidden: true })).toBeInTheDocument()
    await user.click(screen.getByRole('switch', { name: 'Captions only' }))
    expect(router.state.location.search).toContain('captions=1')
    await user.click(screen.getByRole('switch', { name: 'Captions only' }))
    expect(router.state.location.search).not.toContain('captions')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Length' }), 'Any length')
    expect(router.state.location.search).not.toContain('length')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Kind' }), 'film')
    await user.click(screen.getByRole('switch', { name: 'Captions only' }))
    await user.click(screen.getByRole('button', { name: 'Clear these' }))
    expect(router.state.location.search).not.toMatch(/length|captions/)
  })

  it('keeps the filters when searching again, and ignores a value it does not offer', async () => {
    const { user, router } = openApp('/search?q=moon&sort=views&source=nonsense')
    await user.clear(screen.getByRole('searchbox', { name: 'Search titles' }))
    await user.type(screen.getByRole('searchbox', { name: 'Search titles' }), 'bird')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(router.state.location.search).toBe('?q=bird&sort=views&source=nonsense')
    expect(await screen.findByRole('link', { name: /Building a bird box/ })).toBeInTheDocument()   // `source=nonsense` is no filter
  })
})
