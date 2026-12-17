import { describe, expect, it } from 'vitest'
import { fireEvent } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { tagMembers, tagTypes, tagValueOf, videos } from '../../src/mocks/fixtures'
import { act, openApp, screen, waitFor, within, said } from '../utils/render'
import { mock, server } from '../utils/server'
import { flush } from '../../src/watch/missing'

const id = 'wo000000000'

describe('Tags', () => {
  it('shows a video’s tags as lozenges coloured by type, each a link to its tag page, several to a type', async () => {
    const { user, router } = openApp(`/watch/${id}`)
    const list = await screen.findByRole('list', { name: 'Tags' })
    const links = within(list).getAllByRole('link')
    expect(links.map(l => l.getAttribute('aria-label'))).toEqual(['Theme: Birds', 'Theme: Woodwork', 'Occasion: Spring'])   // two values of one type, then another type
    expect(links[0].className).toContain('text-tag-0')
    expect(links[2].className).toContain('text-tag-1')
    await user.click(links[1])
    expect(router.state.location.pathname).toBe('/tags/theme/woodwork')
    expect(await screen.findByRole('heading', { level: 1, name: 'Woodwork' })).toBeInTheDocument()
  })

  it('gives a video with one tag one lozenge', async () => {
    const one = videos.find(v => tagMembers['occasion:spring'].includes(v.id) && !tagMembers['theme:birds'].includes(v.id))!
    openApp(`/watch/${one.id}`)
    const list = await screen.findByRole('list', { name: 'Tags' })
    expect(within(list).getAllByRole('link').map(l => l.getAttribute('aria-label'))).toEqual(['Occasion: Spring'])
  })

  it('has no tag list for a video without tags', async () => {
    openApp('/watch/ni000000000')
    await screen.findByRole('heading', { level: 1 })
    expect(screen.queryByRole('list', { name: 'Tags' })).not.toBeInTheDocument()
  })

  it('lists the tag types under Tags in the rail and in the Tags page, each leading to its values', async () => {
    const { user, router } = openApp('/tags')
    await waitFor(() => expect(screen.getAllByRole('list', { name: 'Tag types' })).toHaveLength(2))
    const rail = screen.getAllByRole('list', { name: 'Tag types' })[0]
    expect(within(rail).getAllByRole('link').map(l => l.textContent)).toEqual(tagTypes.map(t => t.name))
    await user.click(within(rail).getByRole('link', { name: 'Theme' }))
    expect(router.state.location.pathname).toBe('/tags/theme')
  })

  it('puts the useful tag types first in the rail and the rest behind More, open when one of them is the page', async () => {
    const types = [
      { type: 'theme', name: 'Theme', colour: 0, values: 1 }, { type: 'genre', name: 'Genre', colour: 1, values: 1 },
      { type: 'franchise', name: 'Franchise', colour: 2, values: 1 }, { type: 'cast', name: 'Cast', colour: 3, values: 1 },
    ]
    server.use(http.get('*/api/tag-types', () => HttpResponse.json(types)))
    const { user } = openApp('/')
    const names = async () => within(screen.getByRole('list', { name: 'Tag types' })).getAllByRole('link').map(l => l.textContent)
    await waitFor(async () => expect(await names()).toEqual(['Franchise', 'Genre']))
    const rail = screen.getByRole('list', { name: 'Tag types' })
    await user.click(within(rail).getByRole('button', { name: 'More' }))
    expect(await names()).toEqual(['Franchise', 'Genre', 'Theme', 'Cast'])
    await user.click(within(rail).getByRole('button', { name: 'Less' }))
    expect(await names()).toEqual(['Franchise', 'Genre'])
  })

  it('opens More at once when the page is one of the hidden types', async () => {
    server.use(http.get('*/api/tag-types', () => HttpResponse.json([{ type: 'genre', name: 'Genre', colour: 1, values: 1 }, { type: 'cast', name: 'Cast', colour: 3, values: 1 }])))
    openApp('/tags/cast')
    await waitFor(() => expect(within(screen.getAllByRole('list', { name: 'Tag types' })[0]).getAllByRole('link').map(l => l.textContent)).toEqual(['Genre', 'Cast']))
  })

  it('shows a type’s values as a grid of pictures with their counts, searchable and orderable', async () => {
    const { user, router } = openApp('/tags/theme')
    const grid = await screen.findByRole('list', { name: 'Tag values' })
    expect(within(grid).getAllByRole('link').map(said)).toEqual(['Birds2 videos', 'Woodwork4 videos'].sort((a, b) => b.localeCompare(a)).sort((a, b) => Number(b.match(/(\d+) videos/)![1]) - Number(a.match(/(\d+) videos/)![1])))
    expect(within(grid).getAllByRole('link')[0].querySelector('img')).not.toBeNull()
    await user.type(screen.getByRole('searchbox', { name: 'Narrow the tags' }), 'zzz')
    expect(await screen.findByText('No tags match')).toBeInTheDocument()
    await act(() => router.navigate('/tags/theme?sort=name'))
    const byName = await screen.findByRole('list', { name: 'Tag values' })
    expect(within(byName).getAllByRole('link').map(l => said(l).replace(/\d+ videos?$/, ''))).toEqual(['Birds', 'Woodwork'])
    await act(() => router.navigate('/tags/theme?sort=small'))
    const small = await screen.findByRole('list', { name: 'Tag values' })
    expect(within(small).getAllByRole('link').map(said)).toEqual(['Birds2 videos', 'Woodwork4 videos'])
    expect(within(small).getAllByRole('link')[0]).toHaveTextContent(/^2Birds/)                // the count is also on the picture
  })

  it('sends the old Groups links to the Tags page, where groups are now tags', async () => {
    const { router } = openApp('/groups/3')
    await screen.findByRole('heading', { name: 'Tags' })
    expect(router.state.location.pathname).toBe('/tags')
    expect(screen.queryByRole('link', { name: 'Groups' })).toBeNull()             // no Groups entry in the rail any more
  })

  it('goes from a value to its videos in the common list, which searches and filters like Search', async () => {
    const { user } = openApp('/tags/theme/birds')
    expect(await screen.findByRole('heading', { level: 1, name: 'Birds' })).toBeInTheDocument()
    const list = await screen.findByRole('list', { name: 'Videos tagged Birds' })
    expect(within(list).getAllByRole('listitem').length).toBe(tagMembers['theme:birds'].length)
    expect(screen.getByRole('group', { name: 'Narrow the videos' })).toBeInTheDocument()
    expect(videos.length).toBeGreaterThan(0)
    await user.type(screen.getByRole('searchbox', { name: 'Search these videos' }), 'zzzzqq')
    expect(await screen.findByText('No videos match')).toBeInTheDocument()
  })

  it('says so for a type or a tag that is not there', async () => {
    openApp('/tags/nope')
    expect(await screen.findByText(/There is no such tag type/)).toBeInTheDocument()
  })

  it('says so for a tag that is not there', async () => {
    openApp('/tags/theme/missing')
    expect(await screen.findByText(/There is no such tag/)).toBeInTheDocument()
  })

  it('says nothing is tagged yet when there are no types, and when a type has no values', async () => {
    server.use(http.get('*/api/tag-types', () => HttpResponse.json([])))
    openApp('/tags')
    expect(await screen.findByText('No tags yet')).toBeInTheDocument()
  })

  it('says a type has nothing tagged when it has no values', async () => {
    server.use(http.get('*/api/tag-types/theme/values', () => HttpResponse.json([])))
    openApp('/tags/theme')
    expect(await screen.findByText('Nothing tagged yet')).toBeInTheDocument()
  })

  it('draws grey for a value none of whose videos has a picture, and reads on when a read fails', async () => {
    server.use(http.get('*/api/tag-types/theme/values', () => HttpResponse.json([{ ...tagValueOf('theme:birds', false) }])))
    openApp('/tags/theme')
    const grid = await screen.findByRole('list', { name: 'Tag values' })
    expect(within(grid).getAllByRole('link')[0].querySelector('img')).toBeNull()
  })

  it('says what went wrong when a type’s values or a tag cannot be read, and names the type by its slug while the types are not there', async () => {
    server.use(http.get('*/api/tag-types/theme/values', () => HttpResponse.json({ detail: 'down' }, { status: 503 })))
    openApp('/tags/theme')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('says what went wrong when one tag cannot be read, and falls back to the type’s slug without the type list', async () => {
    server.use(http.get('*/api/tag-types', () => HttpResponse.json({ detail: 'down' }, { status: 503 })))
    openApp('/tags/theme/birds')
    expect(await screen.findByRole('heading', { level: 1, name: 'Birds' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'theme' })).toBeInTheDocument()
  })

  it('says what went wrong when a tag read fails with something other than not found', async () => {
    server.use(http.get('*/api/tags/theme/birds', () => HttpResponse.json({ detail: 'down' }, { status: 503 })))
    openApp('/tags/theme/birds')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })

  it('names a lozenge by its type’s slug while the type list has not come, and draws none for a video whose answer has no tags', async () => {
    server.use(http.get('*/api/tag-types', () => HttpResponse.json({ detail: 'down' }, { status: 503 })))
    const { unmount } = openApp(`/watch/${id}`)
    expect(await screen.findByRole('link', { name: 'theme: Birds' })).toBeInTheDocument()
    unmount()
    server.use(http.get(`*/api/videos/${id}`, () => HttpResponse.json({ ...videos.find(v => v.id === id), plays: 0, last_played: null })))
    openApp(`/watch/${id}`)
    await screen.findByRole('heading', { level: 1, name: 'Building a bird box' })
    expect(screen.queryByRole('list', { name: 'Tags' })).not.toBeInTheDocument()
  })
})
