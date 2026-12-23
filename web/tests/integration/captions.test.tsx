import { describe, expect, it } from 'vitest'
import { CAPTIONS_KEY } from '../../src/watch/captions'
import { openApp, screen, waitFor } from '../utils/render'

describe('captions on the watch page', () => {
  it('gives the player the video’s track, on when this browser left them on', async () => {
    localStorage.setItem(CAPTIONS_KEY, 'on')
    openApp('/watch/wo000000000')
    await waitFor(() => expect(document.querySelector('video track')).toHaveAttribute('label', 'English'), { timeout: 5000 })
    expect(document.querySelector('video track')!.getAttribute('src')).toContain('/subtitles/en.vtt')
    expect(await screen.findByRole('button', { name: 'Hide captions' })).toBeInTheDocument()
    localStorage.removeItem(CAPTIONS_KEY)
  })
})
