import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render } from '@testing-library/react'
import { BreakFrame, DONE, inertAround, PLAYED_KEY } from '../../src/watch/break'
import { act, openApp, screen, waitFor, within } from '../utils/render'
import { fireEvent } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { saveSettingsFails } from '../../src/mocks/handlers'
import { mock, server } from '../utils/server'

const id = 'wo000000000'

// jsdom's <video> neither loads nor plays: it is played to a time as Chrome would report it, and its play() and pause() are watched.
// each walks minutes of playing on fake timers: over 5 s on a busy CI runner
describe('Breaks', { timeout: 20_000 }, () => {
  let pause: ReturnType<typeof vi.spyOn>, play: ReturnType<typeof vi.spyOn>
  beforeEach(() => {
    localStorage.clear()
    pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined)
    play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    mock.settings = { ...mock.settings, break_on: 'true', break_url: '/games/play?embed=1', break_minutes: 1, break_limit_minutes: 5 }
  })
  afterEach(() => { vi.restoreAllMocks() })

  const video = () => screen.getByLabelText('Building a bird box, video', { selector: 'video' }) as HTMLVideoElement
  const set = (name: string, value: unknown) => Object.defineProperty(video(), name, { configurable: true, writable: true, value })
  const at = (t: number, paused = false) => act(() => { set('paused', paused); set('currentTime', t); video().dispatchEvent(new Event('timeupdate')) })
  const playFor = (from: number, to: number) => { for (let t = from; t <= to; t++) at(t) }
  const ready = async () => { await screen.findByRole('group', { name: 'Building a bird box' }); await waitFor(() => expect(mock.breakReads).toBeGreaterThan(0)) }
  const frame = () => screen.queryByTitle('Break') as HTMLIFrameElement | null
  const done = (origin = location.origin, source: MessageEventSource | null | undefined = frame()!.contentWindow) =>
    act(() => { window.dispatchEvent(new MessageEvent('message', { data: { type: DONE }, origin, source })) })

  it('keeps what is around inert, and leaves what was already inert as it was', async () => {
    document.body.insertAdjacentHTML('beforeend', '<div id="around"><p inert></p><p></p><span></span></div>')
    const around = document.getElementById('around')!
    const [was, other, cover] = around.children as unknown as HTMLElement[]
    const undo = inertAround(cover)
    try {
      expect(other).toHaveAttribute('inert')
      other.removeAttribute('inert')                                   // as React does when the cinema bars come back
      await waitFor(() => expect(other).toHaveAttribute('inert'))
      around.append(document.createElement('button'))                  // as a player warning does
      await waitFor(() => expect(around.lastElementChild).toHaveAttribute('inert'))
      cover.remove()                                                   // as the break ending does, seen before the undoing
      await new Promise(done => setTimeout(done))
      undo()
      expect(other).not.toHaveAttribute('inert')
      expect(around.lastElementChild).not.toHaveAttribute('inert')
      expect(was).toHaveAttribute('inert')
    } finally {
      undo()
      around.remove()
    }
  })

  it('offers only leaving full screen over a break in full screen, keeping the same page', async () => {
    let full: Element | null = document.documentElement
    Object.defineProperty(document, 'fullscreenEnabled', { value: true, configurable: true })
    Object.defineProperty(document, 'fullscreenElement', { get: () => full, configurable: true })
    document.exitFullscreen = () => { full = null; document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve() }
    try {
      const { user } = openApp(`/watch/${id}`)
      await ready()
      playFor(0, 60)
      const page = frame()!
      expect(screen.getByRole('banner', { hidden: true })).toHaveAttribute('inert')       // nothing covered takes the keyboard
      await user.click(within(page.parentElement!).getByRole('button', { name: 'Leave full screen' }))
      expect(full).toBeNull()
      expect(within(page.parentElement!).queryByRole('button')).toBeNull()
      expect(frame()).toBe(page)
      expect(screen.getByRole('banner')).not.toHaveAttribute('inert')
    } finally {
      for (const k of ['fullscreenEnabled', 'fullscreenElement', 'exitFullscreen'] as const) delete (document as unknown as Record<string, unknown>)[k]
    }
  })

  it('pauses after the minutes of playing and shows the page until it says it is done', async () => {
    openApp(`/watch/${id}`)
    await ready()
    playFor(0, 59)
    expect(frame()).toBeNull()
    expect(localStorage.getItem(PLAYED_KEY)).toBe('59')
    at(60)
    expect(frame()).toHaveAttribute('src', '/games/play?embed=1')
    expect(pause).toHaveBeenCalled()
    pause.mockClear()
    act(() => { video().dispatchEvent(new Event('play')) })       // the controls or a key cannot play through it
    expect(pause).toHaveBeenCalledTimes(1)
    at(61)                                                         // nor does a late time update count
    done('http://elsewhere.example')                               // another origin is not the page
    expect(frame()).not.toBeNull()
    play.mockRejectedValueOnce(new DOMException('Autoplay refused', 'NotAllowedError'))   // left paused, with its play button
    done()
    expect(frame()).toBeNull()
    expect(play).toHaveBeenCalled()
    await waitFor(() => expect(mock.breakEvents.map(b => b.event)).toEqual(expect.arrayContaining([
      { event: 'start', position: 60 },
      { event: 'end', position: 61, resumed: false, how: 'done' },        // the browser refused, so the log does not say it played
    ])))
    expect(localStorage.getItem(PLAYED_KEY)).toBe('0')
    pause.mockClear()
    act(() => { video().dispatchEvent(new Event('play')) })       // after it, playing is left alone
    expect(pause).not.toHaveBeenCalled()
  })

  it('counts only playing, carried over from earlier videos', async () => {
    localStorage.setItem(PLAYED_KEY, '50')
    openApp(`/watch/${id}`)
    await ready()
    at(0)
    at(1, true); at(9, true)                                        // paused: nothing counts
    act(() => { set('currentTime', 300); video().dispatchEvent(new Event('seeking')) })
    playFor(300, 309)                                            // 50 + 9 seconds
    expect(frame()).toBeNull()
    at(310)
    expect(frame()).not.toBeNull()
  })

  it('comes at once on Break now, and the count starts again after it', async () => {
    localStorage.setItem(PLAYED_KEY, '30')
    const { user } = openApp(`/watch/${id}`)
    await ready()
    expect(await screen.findByRole('button', { name: 'Break now · next in 0:30' })).toBeInTheDocument()
    playFor(0, 10)                                                  // playing counts down; pausing does not
    at(20, true)
    expect(screen.getByRole('button', { name: 'Break now · next in 0:20' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Break now/ }))
    expect(frame()).toHaveAttribute('src', '/games/play?embed=1')
    expect(pause).toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /^Break now/ })).not.toBeInTheDocument()
    done()
    expect(frame()).toBeNull()
    expect(play).not.toHaveBeenCalled()                            // it was paused when the break began, so it stays paused
    await waitFor(() => expect(mock.breakEvents.map(b => b.event)).toEqual(expect.arrayContaining([     // (another test's late report may be in the list too)
      { event: 'start', position: 20, how: 'button' },
      { event: 'end', position: 20, resumed: false, how: 'done' },
    ])))
    expect(localStorage.getItem(PLAYED_KEY)).toBe('0')
    expect(screen.getByRole('button', { name: 'Break now · next in 1:00' })).toBeInTheDocument()
  })

  it('plays on after a break that began while playing, and a failed report changes nothing', async () => {
    server.use(http.post('*/api/videos/:id/break-event', () => HttpResponse.error()))
    openApp(`/watch/${id}`)
    await ready()
    playFor(0, 60)
    expect(frame()).not.toBeNull()
    done()
    await waitFor(() => expect(play).toHaveBeenCalled())
    expect(frame()).toBeNull()
  })

  it('stays paused when the time limit ends the break', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      openApp(`/watch/${id}`)
      await ready()
      playFor(0, 60)
      expect(frame()).not.toBeNull()
      act(() => { vi.advanceTimersByTime(5 * 60_000) })
      expect(frame()).toBeNull()
      expect(play).not.toHaveBeenCalled()
      await waitFor(() => expect(mock.breakEvents.map(b => b.event)).toContainEqual({ event: 'end', position: 60, resumed: false, how: 'limit' }))
    } finally { vi.useRealTimers() }
  })

  it('never comes while breaks are off', async () => {
    mock.settings = { ...mock.settings, break_on: 'false' }
    openApp(`/watch/${id}`)
    await ready()
    playFor(0, 120)
    expect(frame()).toBeNull()
    expect(localStorage.getItem(PLAYED_KEY)).toBeNull()
    expect(screen.queryByRole('button', { name: /^Break now/ })).not.toBeInTheDocument()
  })

  it('says how a page ends a break, and saves the settings', async () => {
    mock.settings = { ...mock.settings, break_on: 'false', break_url: '', break_minutes: 20, break_limit_minutes: 10 }
    const { user } = openApp('/admin/settings?tab=breaks')
    const url = await screen.findByRole('textbox', { name: 'Page to show' })
    expect(screen.getByText(/ends the break by sending/)).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /Take breaks/ }))
    await user.click(screen.getByRole('button', { name: 'Save breaks' }))
    expect(await screen.findByText('Enter the page to show, or turn breaks off.')).toBeInTheDocument()
    await user.type(url, '/games/play')
    const minutes = screen.getByRole('textbox', { name: 'Minutes of playing between breaks' })
    await user.clear(minutes); await user.type(minutes, '15')
    const limit = screen.getByRole('textbox', { name: 'Longest break (minutes)' })
    await user.clear(limit); await user.type(limit, '3')
    await user.click(screen.getByRole('button', { name: 'Save breaks' }))
    expect(await screen.findByText('Saved', { selector: '[role=status]' })).toBeInTheDocument()
    expect(mock.settings).toMatchObject({ break_on: 'true', break_url: '/games/play', break_minutes: 15, break_limit_minutes: 3 })
  })

  it('edits the days the time between breaks changes on, one a day, in date order', async () => {
    mock.settings = { ...mock.settings, break_schedule: '2026-12-20=10,2026-12-10=30' }
    const { user } = openApp('/admin/settings?tab=breaks')
    const days = await screen.findByRole('list', { name: 'Days the time between breaks changes' })
    expect(within(days).getAllByRole('textbox').map(i => i.getAttribute('aria-label'))).toEqual(['Minutes from 2026-12-10', 'Minutes from 2026-12-20'])
    const add = async (day: string, minutes: string) => {
      fireEvent.change(screen.getByLabelText('Day'), { target: { value: day } })
      await user.clear(screen.getByRole('textbox', { name: 'Minutes between breaks from then' }))
      await user.type(screen.getByRole('textbox', { name: 'Minutes between breaks from then' }), minutes)
      await user.click(screen.getByRole('button', { name: 'Set day' }))
    }
    const row = screen.getByRole('textbox', { name: 'Minutes from 2026-12-10' })
    await user.clear(row)                                  // half typed: it stays empty, and a decimal can be typed
    expect(row).toHaveValue('')
    await user.type(row, '35.5')
    expect(row).toHaveValue('35.5')
    fireEvent.change(screen.getByRole('textbox', { name: 'Minutes of playing between breaks' }), { target: { value: 'x' } })
    fireEvent.change(screen.getByRole('textbox', { name: 'Minutes of playing between breaks' }), { target: { value: '20' } })
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2026-12-02' } })
    await user.type(screen.getByRole('textbox', { name: 'Minutes between breaks from then' }), '8{Enter}')   // Enter adds the day, not saves the form
    expect(within(screen.getByRole('list', { name: 'Days the time between breaks changes' })).getByRole('textbox', { name: 'Minutes from 2026-12-02' })).toHaveValue('8')
    expect(mock.settings.break_schedule).toBe('2026-12-20=10,2026-12-10=30')
    await add('2026-12-20', '12')                    // a day already listed is overridden
    await add('2026-12-01', '40')                    // an earlier day goes first
    await add('2026-12-05', '0')
    expect(await screen.findByText('Enter the minutes between breaks, from 1 to 1440.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '' } })
    await user.click(screen.getByRole('button', { name: 'Set day' }))
    expect(screen.getByText('Choose the day this takes effect.')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Days the time between breaks changes' })).getAllByRole('textbox').map(i => (i as HTMLInputElement).value)).toEqual(['40', '8', '35.5', '12'])
    await user.clear(screen.getByRole('textbox', { name: 'Minutes from 2026-12-20' }))   // a half-typed day cannot be saved
    await user.click(screen.getByRole('button', { name: 'Save breaks' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('from 1 to 1440')
    expect(mock.settings.break_schedule).toBe('2026-12-20=10,2026-12-10=30')
    await user.type(screen.getByRole('textbox', { name: 'Minutes from 2026-12-20' }), '12')
    await user.click(screen.getByRole('button', { name: /Remove 2026-12-10/ }))
    await user.click(screen.getByRole('button', { name: 'Save breaks' }))
    expect(await screen.findByText('Saved', { selector: '[role=status]' })).toBeInTheDocument()
    expect(mock.settings.break_schedule).toBe('2026-12-01=40,2026-12-02=8,2026-12-20=12')
  })

  it('says when the breaks could not be saved', async () => {
    server.use(saveSettingsFails)
    const { user } = openApp('/admin/settings?tab=breaks')
    await user.click(await screen.findByRole('checkbox', { name: /Take breaks/ }))     // off: the page is kept, and not needed
    await user.click(screen.getByRole('button', { name: 'Save breaks' }))
    expect((await screen.findAllByText(/The breaks were not changed\./)).length).toBeGreaterThan(0)
  })
})

describe('The focus in a break', () => {
  const page = <BreakFrame url="/games/play" limitMinutes={2} onDone={() => undefined} />
  it('goes to the page once it has loaded, and back where it was after', () => {
    const { rerender } = render(<><button>Play</button></>)
    const before = screen.getByRole('button', { name: 'Play' })
    before.focus()
    rerender(<><button>Play</button>{page}</>)
    fireEvent.load(screen.getByTitle('Break'))
    expect(screen.getByTitle('Break')).toHaveFocus()
    rerender(<><button>Play</button></>)
    expect(before).toHaveFocus()
  })

  it('goes back in full screen too, where what is around is inert until the break ends', () => {
    Object.defineProperty(document, 'fullscreenElement', { get: () => document.documentElement, configurable: true })
    try {
      const { rerender } = render(<><button>Play</button></>)
      const before = screen.getByRole('button', { name: 'Play' })
      before.focus()
      const wasInert: boolean[] = []
      before.addEventListener('focus', () => wasInert.push(before.hasAttribute('inert')))      // jsdom focuses what is inert; a browser does not
      rerender(<><button>Play</button>{page}</>)
      expect(before).toHaveAttribute('inert')
      fireEvent.load(screen.getByTitle('Break'))
      rerender(<><button>Play</button></>)
      expect(before).toHaveFocus()
      expect(wasInert).toEqual([false])
    } finally { delete (document as unknown as Record<string, unknown>).fullscreenElement }
  })

  it('goes to the player when what had it is gone, as Break now is', () => {
    const player = (broken: boolean) => <div role="group" aria-label="Player"><button>Play</button>{broken ? page : <button>Break now</button>}</div>
    const { rerender } = render(player(false))
    screen.getByRole('button', { name: 'Break now' }).focus()
    rerender(player(true))
    fireEvent.load(screen.getByTitle('Break'))
    rerender(player(false))
    expect(screen.getByRole('button', { name: 'Play' })).toHaveFocus()
  })

  it('is left where someone has since put it', () => {
    const { rerender } = render(<><button>Play</button><input aria-label="Search" /></>)
    screen.getByRole('button', { name: 'Play' }).focus()
    rerender(<><button>Play</button><input aria-label="Search" />{page}</>)
    fireEvent.load(screen.getByTitle('Break'))
    screen.getByRole('textbox', { name: 'Search' }).focus()
    rerender(<><button>Play</button><input aria-label="Search" /></>)
    expect(screen.getByRole('textbox', { name: 'Search' })).toHaveFocus()
  })

  it('stays with someone typing', () => {
    render(<><input aria-label="Search" />{page}</>)
    screen.getByRole('textbox', { name: 'Search' }).focus()
    fireEvent.load(screen.getByTitle('Break'))
    expect(screen.getByRole('textbox', { name: 'Search' })).toHaveFocus()
  })
})

describe('A break page that never says it is done', () => {
  afterEach(() => { vi.useRealTimers() })
  it('ends at the time limit', () => {
    vi.useFakeTimers()
    const onDone = vi.fn()
    render(<BreakFrame url="https://games.example/play" limitMinutes={2} onDone={onDone} />)
    vi.advanceTimersByTime(119_000)
    expect(onDone).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1_000)
    expect(onDone).toHaveBeenCalledTimes(1)
  })
})
