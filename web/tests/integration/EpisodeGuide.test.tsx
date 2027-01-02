import { delay, http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import type { EpisodeGuide, VideoEpisode } from '../../src/api'
import { channels, videos } from '../../src/mocks/fixtures'
import { openApp, screen, within } from '../utils/render'
import { server } from '../utils/server'

const video = videos.find(v => v.id === 'wo000000000')!

const about: VideoEpisode[] = [{
  id: 'c:1:2', channel_id: video.channel_id, season: 1, number: 2, title: 'Bird Box',
  sources: [
    { key: 'a', name: 'First Guide', url: 'https://example.org/e', facts: [
      { field: 'teaches', label: 'Teaches', kind: 'text', values: [{ value: 'Joints', url: null }] },
      { field: 'who', label: 'Who', kind: 'list', values: [{ value: 'Robin', url: null }] },
      { field: 'notes', label: 'Notes', kind: 'link', values: [{ value: 'Slides', url: 'https://example.org/s' }] },
    ] },
    { key: 'b', name: 'Second Guide', url: null, facts: [{ field: 'teaches', label: 'Teaches', kind: 'text', values: [{ value: 'Measuring', url: null }] }] },
  ],
}]

const guide: EpisodeGuide = {
  filters: [{ field: 'who', label: 'Who', values: ['Robin', 'Wren'] }],
  episodes: [
    { id: 'c:1:1', season: 1, number: 1, title: 'Bird Table', video: null, headline: 'Sawing', values: { who: ['Wren'] } },
    { id: 'c:1:2', season: 1, number: 2, title: 'Bird Box', video, headline: 'Joints', values: { who: ['Robin'] } },
    { id: 'c:2:1', season: 2, number: 1, title: 'Feeder', video: { ...video, id: 'ki000000001', thumbnail: null }, headline: '', values: {} },
  ],
}

describe('About this episode', () => {
  it('says what each source says of the episode, the first open', async () => {
    server.use(http.get('*/api/videos/:id/episodes', () => HttpResponse.json(about)))
    openApp(`/watch/${video.id}`)
    const section = await screen.findByRole('region', { name: 'About series 1, episode 2' })
    expect(within(section).getByRole('heading', { name: 'Series 1, episode 2: Bird Box' })).toBeInTheDocument()
    expect(within(section).getByText('Joints')).toBeVisible()
    expect(within(section).getByText('Robin')).toBeVisible()
    expect(within(section).getByRole('link', { name: 'Slides' })).toHaveAttribute('href', 'https://example.org/s')
    expect(within(section).getByRole('link', { name: 'Read it at First Guide' })).toBeInTheDocument()
    expect(within(section).getByText('Measuring')).not.toBeVisible()
  })
})

describe('A programme’s guide', () => {
  const open = () => {
    server.use(http.get('*/api/channels/:id/episodes', () => HttpResponse.json(guide)))
    return openApp(`/channels/${video.channel_id}`)
  }

  it('lists the episodes by series, in order, and leaves the videos a tab away', async () => {
    const { user, router } = open()
    const first = await screen.findByRole('region', { name: 'Series 1' })
    expect(within(first).getAllByRole('listitem').map(li => li.textContent)).toEqual(['1Bird TableSawingNot in the library', '2Bird BoxJoints'])
    expect(within(first).getAllByRole('link')).toHaveLength(1)
    await user.click(screen.getByRole('link', { name: 'Videos' }))
    expect(router.state.location.search).toBe('?tab=videos')
    expect(screen.queryByRole('region', { name: 'Series 1' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Guide' }))
    expect(await screen.findByRole('region', { name: 'Series 2' })).toBeInTheDocument()
  })

  it('leaves the videos within reach while the guide is still being asked for', async () => {
    server.use(http.get('*/api/channels/:id/episodes', () => delay('infinite')))
    const { user, router } = openApp(`/channels/${video.channel_id}`)
    await user.click(await screen.findByRole('link', { name: 'Videos' }))
    expect(router.state.location.search).toBe('?tab=videos')
    expect(await screen.findByRole('list', { name: /^Videos from/ })).toBeInTheDocument()
  })

  it('narrows by words and by a choice', async () => {
    const { user } = open()
    await screen.findByRole('region', { name: 'Series 1' })
    await user.type(screen.getByRole('searchbox', { name: 'Search the episodes' }), 'bird joints')
    expect(screen.queryByText('Feeder')).not.toBeInTheDocument()
    expect(screen.queryByText('Bird Table')).not.toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox', { name: 'Search the episodes' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Who' }), 'Wren')
    expect(screen.getByText('Bird Table')).toBeInTheDocument()
    expect(screen.queryByText('Bird Box')).not.toBeInTheDocument()
    await user.type(screen.getByRole('searchbox', { name: 'Search the episodes' }), 'nothing')
    expect(screen.getByRole('status')).toHaveTextContent('No episode matches.')
  })
})

describe('An Oak lesson', () => {
  const resources = { field: 'resources', label: 'Resources', kind: 'link' as const, values: [{ value: 'Worksheet', url: 'api/oak/file/oak-a/worksheet.pdf' }] }

  it('counts units and lessons, and links to the files Tubes keeps', async () => {
    server.use(http.get('*/api/videos/:id/episodes', () => HttpResponse.json([{ ...about[0], sources: [{ key: 'oak', name: 'Oak National Academy', url: null, facts: [resources] }] }])))
    openApp(`/watch/${video.id}`)
    const section = await screen.findByRole('region', { name: 'About unit 1, lesson 2' })
    expect(within(section).getByRole('link', { name: 'Worksheet' }).getAttribute('href')).toContain('api/oak/file/oak-a/worksheet.pdf')
  })

  it('heads its guide by unit', async () => {
    server.use(
      http.get('*/api/channels/:id/episodes', () => HttpResponse.json(guide)),
      http.get('*/api/channels', () => HttpResponse.json(channels.map(c => (c.id === video.channel_id ? { ...c, platform: 'oak' } : c)))),
      http.get('*/api/channels/:id', () => HttpResponse.json({ ...channels.find(c => c.id === video.channel_id)!, platform: 'oak' })),
    )
    openApp(`/channels/${video.channel_id}`)
    expect(await screen.findByRole('region', { name: 'Unit 1' })).toBeInTheDocument()
  })
})
