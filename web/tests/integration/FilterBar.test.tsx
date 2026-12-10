import { renderRoutes } from 'strata-react/testing'
import { describe, expect, it } from 'vitest'
import { FilterBar } from '../../src/watch/FilterBar'
import { screen } from '../utils/render'

describe('FilterBar', () => {
  it('draws only its selects when it has nothing for a More filters panel', () => {
    renderRoutes([{ path: '/', element: <FilterBar label="Narrow" fields={[{ param: 'a', label: 'Letter', any: 'Any letter', options: [{ value: 'x', label: 'X' }] }]} /> }], { route: '/?a=x' })
    expect(screen.getByRole('combobox', { name: 'Letter' })).toHaveValue('x')
    expect(screen.queryByRole('button', { name: /More filters/ })).toBeNull()
  })
})
