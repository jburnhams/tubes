import type { Meta, StoryObj } from '@storybook/react-vite'
import { videosError, videosLoading, videosMeant } from '../src/mocks/handlers'
import { AppAt } from './app-at'

const meta = {
  title: 'Watching/Search',
  render: () => <AppAt route="/search?q=the" />,
  tags: ['visual-wide'],
} satisfies Meta
export default meta
type Story = StoryObj<typeof meta>

export const Results: Story = {}
export const Filtered: Story = { render: () => <AppAt route="/search?q=a&sort=views&channel=UCworkshop00000000000001&length=medium" /> }
export const NoWords: Story = { render: () => <AppAt route="/search" /> }
export const NoMatch: Story = { render: () => <AppAt route="/search?q=zebra" /> }
export const Misspelt: Story = { render: () => <AppAt route="/search?q=brid" />, beforeEach: ({ msw }) => msw.use(videosMeant(['bird'], null)) }
export const DidYouMean: Story = { render: () => <AppAt route="/search?q=box" />, beforeEach: ({ msw }) => msw.use(videosMeant([], 'bird')) }
export const Loading: Story = { beforeEach: ({ msw }) => msw.use(videosLoading) }
export const ServerError: Story = { beforeEach: ({ msw }) => msw.use(videosError) }
export const Phone: Story = { tags: ['visual-phone'] }
