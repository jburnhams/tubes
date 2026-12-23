import { fireEvent } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { CAPTIONS_KEY } from '../../src/watch/captions'
import { openApp, screen, waitFor } from '../utils/render'
import { server } from '../utils/server'

describe('captions on the watch page', () => {
  it('gives the player the video’s track, on when this browser left them on', async () => {
    localStorage.setItem(CAPTIONS_KEY, JSON.stringify({ on: true, label: 'English' }))
    openApp('/watch/wo000000000')
    await waitFor(() => expect(document.querySelector('video track')).toHaveAttribute('label', 'English'), { timeout: 5000 })
    expect(document.querySelector('video track')!.getAttribute('src')).toContain('/subtitles/en.vtt')
    expect(await screen.findByRole('button', { name: 'Hide captions' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Hide captions' }))
    await waitFor(() => expect(JSON.parse(localStorage.getItem(CAPTIONS_KEY)!)).toEqual({ on: false, label: 'English' }))
    localStorage.removeItem(CAPTIONS_KEY)
  })

  it('waits for the server to find them, and survives a browser that keeps nothing', async () => {
    let asked = 0
    server.use(http.get('*/api/videos/:id/subtitles', () => HttpResponse.json(asked++ ? { state: 'ready', tracks: [{ file: 'en.vtt', language: 'en', label: 'English' }] } : { state: 'fetching', tracks: [] })))
    localStorage.setItem(CAPTIONS_KEY, 'not json')
    const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full') })
    openApp('/watch/wo000000000')
    fireEvent.click(await screen.findByRole('button', { name: 'Show captions' }, { timeout: 10000 }))
    expect(await screen.findByRole('button', { name: 'Hide captions' })).toBeInTheDocument()
    full.mockRestore()
    localStorage.removeItem(CAPTIONS_KEY)
  }, 20000)

  it('starts off in a browser that has made no choice', async () => {
    localStorage.removeItem(CAPTIONS_KEY)
    openApp('/watch/wo000000000')
    expect(await screen.findByRole('button', { name: 'Show captions' }, { timeout: 10000 })).toBeInTheDocument()
  }, 20000)
})
