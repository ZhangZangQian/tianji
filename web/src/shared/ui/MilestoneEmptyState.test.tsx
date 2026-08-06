import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it } from 'vitest'

import i18n from '@/shared/i18n'

import { MilestoneEmptyState } from './MilestoneEmptyState'

describe('MilestoneEmptyState', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en-US')
  })

  it('renders the milestone message beneath a page header with a workspace return link', () => {
    render(
      <MemoryRouter>
        <MilestoneEmptyState title="Sessions" description="Session history is not ready yet." />
      </MemoryRouter>,
    )

    expect(screen.getByRole('region', { name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getByText('Session history is not ready yet. This capability is available in a later milestone.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Return to workspace' })).toHaveAttribute('href', '/workspace')
    expect(screen.getByRole('region', { name: 'Sessions' })).toHaveTextContent(
      'Return to workspace.',
    )
  })
})
