import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { streams } from '../../src/mocks/fixtures'
import { MAX_RECOVERIES, STALL_MS, TICK_MS, useStallWatch } from '../../src/watch/stall'

/** A <video> that plays when told to: `time` moves only through `play(seconds)`, as the browser's does while it has data. */
function fakeVideo() {
  const v = { currentTime: 10, paused: false, ended: false, readyState: 4, buffered: { length: 1, start: () => 0, end: () => 24 } }
  return v as unknown as HTMLVideoElement
}

describe('useStallWatch', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const ahead = { ...streams.playable, seconds: 90 }
  const at = { ...streams.playable, seconds: 11 }

  it('asks for a rebuild once the playhead has stood still with the copy ahead of it, and says what the player saw', () => {
    const video = fakeVideo()
    const recover = vi.fn()
    const { result } = renderHook(() => useStallWatch(() => video, ahead, 0, recover))
    act(() => { vi.advanceTimersByTime(STALL_MS - TICK_MS) })
    expect(recover).not.toHaveBeenCalled()
    expect(result.current.verdict).toBe('buffering')
    act(() => { vi.advanceTimersByTime(4 * TICK_MS) })
    expect(recover).toHaveBeenCalledTimes(1)
    expect(recover).toHaveBeenCalledWith(10, { buffered: [[0, 24]], readyState: 4 })
  })

  it('only waits when the playhead is at the end of what the server has', () => {
    const video = fakeVideo()
    const recover = vi.fn()
    const { result } = renderHook(() => useStallWatch(() => video, at, 0, recover))
    act(() => { vi.advanceTimersByTime(STALL_MS * 3) })
    expect(recover).not.toHaveBeenCalled()
    expect(result.current.verdict).toBe('waiting')
  })

  it('does nothing while it plays, and stops rebuilding after MAX_RECOVERIES', () => {
    const video = fakeVideo()
    const recover = vi.fn()
    const { rerender } = renderHook(({ n }) => useStallWatch(() => video, ahead, n, recover), { initialProps: { n: 0 } })
    for (let i = 0; i < 10; i++) { act(() => { video.currentTime += 1; vi.advanceTimersByTime(TICK_MS) }) }
    expect(recover).not.toHaveBeenCalled()
    rerender({ n: MAX_RECOVERIES })
    act(() => { vi.advanceTimersByTime(STALL_MS * 2) })
    expect(recover).not.toHaveBeenCalled()
  })

  it('waits for the player to be in the page', () => {
    const recover = vi.fn()
    const { result } = renderHook(() => useStallWatch(() => null, ahead, 0, recover))
    act(() => { vi.advanceTimersByTime(STALL_MS * 2) })
    expect(recover).not.toHaveBeenCalled()
    expect(result.current.verdict).toBe('moving')
  })
})
