// What a search did with a word that may be misspelt (src/tubes/fuzzy.py): the near words whose titles are listed too, and, when the
// words typed find plenty but a far commoner spelling exists, a link to search that instead. The filters in the URL are kept.
import { useSearchParams } from 'react-router'
import { TextLink } from 'strata-react'
import type { VideoFilter } from '../api'
import { useMeant } from './useVideos'

export function Meant({ filter }: { filter: VideoFilter }) {
  const { also = [], did_you_mean: meant } = useMeant(filter)
  const [params] = useSearchParams()
  if (!also.length && !meant) return null
  const to = new URLSearchParams(params)
  if (meant) to.set('q', meant)
  return (
    <div role="status" className="mb-3 text-tube-sm text-tube-quiet">
      {!!also.length && <p>Also showing results for {also.map(w => `“${w}”`).join(', ')}</p>}
      {meant && <p>Did you mean <TextLink to={`?${to}`}>{meant}</TextLink>?</p>}
    </div>
  )
}
