// Full screen for the whole app (watch/fullScreen.ts): the top bar and the player share the switch, it lasts from one video to the
// next, and the Watch page's bars go away while a video plays. jsdom has no Fullscreen API, so a small one stands in.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DONE, PLAYED_KEY } from '../../src/watch/break'
import { AWAY_MS, setAppFull } from '../../src/watch/fullScreen'
import { fireEvent } from '@testing-library/react'
import { act, openApp, screen, waitFor, within } from '../utils/render'
import { mock } from '../utils/server'

let full: Element | null = null
const change = (el: Element | null) => { full = el; document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve() }
beforeEach(() => {
  full = null
  Object.defineProperty(document, 'fullscreenEnabled', { value: true, configurable: true })
  Object.defineProperty(document, 'fullscreenElement', { get: () => full, configurable: true })
  document.documentElement.requestFullscreen = () => change(document.documentElement)
  document.exitFullscreen = () => change(null)
})
afterEach(() => {
  vi.useRealTimers()
  for (const k of ['fullscreenEnabled', 'fullscreenElement', 'exitFullscreen'] as const) delete (document as unknown as Record<string, unknown>)[k]
  delete (document.documentElement as unknown as Record<string, unknown>).requestFullscreen
})

const shell = () => document.querySelector('.tube')!

describe('Full screen', () => {
  it('keeps the app full screen when Up next is picked', async () => {
    const { user, router } = openApp('/watch/wo000000000')
    await user.click(await screen.findByRole('button', { name: 'Full screen app' }))
    expect(shell()).toHaveAttribute('data-cinema')
    const next = await screen.findByRole('list', { name: 'Up next' })
    await user.click(within(next).getAllByRole('link')[0])
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/watch/wo000000000'))
    expect(full).toBe(document.documentElement)
    expect(shell()).toHaveAttribute('data-cinema')
    await user.click(screen.getByRole('button', { name: 'Leave full screen app' }))
    expect(shell()).not.toHaveAttribute('data-cinema')
  })

  it('shares the switch with the player, and is a cinema only on the Watch page', async () => {
    const { user } = openApp('/watch/wo000000000')
    const player = await screen.findByRole('group', { name: 'Building a bird box' })
    await user.click(await within(player).findByRole('button', { name: 'Full screen' }))
    expect(full).toBe(document.documentElement)
    await user.click(screen.getByRole('link', { name: 'Home' }))
    expect(full).toBe(document.documentElement)
    expect(shell()).not.toHaveAttribute('data-cinema')
  })

  it('leaves the page as it is when the browser refuses, or is already as asked', async () => {
    const { user } = openApp('/watch/wo000000000')
    const ask = vi.fn(() => Promise.reject(new Error('refused')))
    document.documentElement.requestFullscreen = ask
    await user.click(await screen.findByRole('button', { name: 'Full screen app' }))
    expect(shell()).not.toHaveAttribute('data-cinema')
    setAppFull(false)                                       // not full screen: nothing to leave
    expect(ask).toHaveBeenCalledTimes(1)
  })

  it('keeps a folded rail folded round the player', async () => {
    const { user } = openApp('/watch/wo000000000')
    await user.click(await screen.findByRole('button', { name: 'Fold the menu' }))
    await user.click(screen.getByRole('button', { name: 'Full screen app' }))
    expect(shell()).toHaveAttribute('data-cinema', 'folded')
  })

  it('slides the bars away while a video plays and brings them back when the pointer moves', async () => {
    openApp('/watch/wo000000000')
    await screen.findByRole('group', { name: 'Building a bird box' })
    const video = document.querySelector('video')!
    vi.useFakeTimers()
    act(() => { void document.documentElement.requestFullscreen() })
    Object.defineProperty(video, 'paused', { value: false, configurable: true })
    fireEvent.play(video)
    act(() => { vi.advanceTimersByTime(AWAY_MS) })
    expect(shell()).toHaveAttribute('data-away')
    fireEvent.pointerMove(video)
    expect(shell()).not.toHaveAttribute('data-away')
    fireEvent.pointerMove(screen.getByRole('region', { name: 'Up next' }))       // resting on a bar keeps them
    act(() => { vi.advanceTimersByTime(AWAY_MS) })
    expect(shell()).not.toHaveAttribute('data-away')
    fireEvent.pointerMove(video)
    act(() => { vi.advanceTimersByTime(AWAY_MS) })
    expect(shell()).toHaveAttribute('data-away')
    Object.defineProperty(video, 'paused', { value: true, configurable: true })
    fireEvent.pause(video)
    expect(shell()).not.toHaveAttribute('data-away')
  })

  it('hides the pointer with the bars only while the window has the focus', async () => {
    openApp('/watch/wo000000000')
    await screen.findByRole('group', { name: 'Building a bird box' })
    const video = document.querySelector('video')!
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    vi.useFakeTimers()
    act(() => { void document.documentElement.requestFullscreen() })
    Object.defineProperty(video, 'paused', { value: false, configurable: true })
    fireEvent.play(video)
    act(() => { vi.advanceTimersByTime(AWAY_MS) })
    expect(shell()).toHaveAttribute('data-away')                           // the bars still go
    expect(shell()).not.toHaveAttribute('data-hide-pointer')
    focus.mockReturnValue(true)
    fireEvent.focus(window)
    expect(shell()).toHaveAttribute('data-hide-pointer')
    focus.mockReturnValue(false)
    fireEvent.blur(window)
    expect(shell()).not.toHaveAttribute('data-hide-pointer')
    focus.mockRestore()
  })

  it('shows the pointer from shortly before a break until it ends', async () => {
    localStorage.setItem(PLAYED_KEY, '40')
    mock.settings = { ...mock.settings, break_on: 'true', break_url: '/games/play', break_minutes: 1 }
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined)
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    try {
      openApp('/watch/wo000000000')
      await screen.findByRole('button', { name: 'Break now · next in 0:20' })
      const video = document.querySelector('video')!
      const at = (t: number) => act(() => { Object.defineProperty(video, 'currentTime', { value: t, configurable: true, writable: true }); video.dispatchEvent(new Event('timeupdate')) })
      vi.useFakeTimers()
      act(() => { void document.documentElement.requestFullscreen() })
      Object.defineProperty(video, 'paused', { value: false, configurable: true })
      fireEvent.play(video)
      act(() => { vi.advanceTimersByTime(AWAY_MS) })
      for (let t = 0; t <= 9; t++) at(t)
      expect(shell()).toHaveAttribute('data-hide-pointer')                 // 11 seconds to go
      at(10)
      expect(shell()).toHaveAttribute('data-away')                         // the bars stay away: only the pointer is back
      expect(shell()).not.toHaveAttribute('data-hide-pointer')
      for (let t = 11; t <= 20; t++) at(t)
      const page = screen.getByTitle<HTMLIFrameElement>('Break')
      expect(shell()).not.toHaveAttribute('data-hide-pointer')
      act(() => { window.dispatchEvent(new MessageEvent('message', { data: { type: DONE }, origin: location.origin, source: page.contentWindow })) })
      expect(screen.queryByTitle('Break')).toBeNull()
      act(() => { vi.advanceTimersByTime(AWAY_MS) })
      expect(shell()).toHaveAttribute('data-hide-pointer')                 // a whole count to the next
    } finally {
      focus.mockRestore()
      vi.restoreAllMocks()
      localStorage.clear()
    }
  })

  it('takes the bars away at once when the mouse leaves the window', async () => {
    openApp('/watch/wo000000000')
    await screen.findByRole('group', { name: 'Building a bird box' })
    const video = document.querySelector('video')!
    vi.useFakeTimers()
    const bar = screen.getByRole('region', { name: 'Up next' })
    act(() => { void document.documentElement.requestFullscreen() })
    Object.defineProperty(video, 'paused', { value: false, configurable: true })
    fireEvent.play(video)
    fireEvent.pointerOut(bar, { pointerType: 'touch' })                    // a lifted finger is not leaving
    fireEvent.pointerOut(bar, { pointerType: 'mouse', relatedTarget: video })
    expect(shell()).not.toHaveAttribute('data-away')
    fireEvent.pointerMove(bar)
    fireEvent.pointerOut(bar, { pointerType: 'mouse' })                    // off to another screen, by way of a bar
    expect(shell()).toHaveAttribute('data-away')
    fireEvent.play(video)                                                  // the next video
    expect(shell()).toHaveAttribute('data-away')
    fireEvent.keyDown(document.body, { key: 'm' })
    expect(shell()).not.toHaveAttribute('data-away')
    act(() => { vi.advanceTimersByTime(AWAY_MS) })
    expect(shell()).toHaveAttribute('data-away')                           // and go again by themselves
    fireEvent.play(video)                                                  // resuming after a break
    expect(shell()).toHaveAttribute('data-away')
    fireEvent.pointerMove(video)                                           // the mouse is back
    expect(shell()).not.toHaveAttribute('data-away')
    fireEvent.play(video)
    expect(shell()).not.toHaveAttribute('data-away')
  })
})
