import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { EmptyState } from './EmptyState'

describe('EmptyState', () => {
  it('renders the supplied title as a level-two heading', () => {
    render(<EmptyState title="No sessions yet" />)

    expect(screen.getByRole('heading', { level: 2, name: 'No sessions yet' })).toBeInTheDocument()
  })

  it('renders every optional slot when supplied', () => {
    render(
      <EmptyState
        title="No sessions"
        description="Start a new conversation to see it here."
        icon={<span aria-label="Empty sessions">★</span>}
        action={<button>New session</button>}
      />,
    )

    expect(screen.getByLabelText('Empty sessions')).toBeInTheDocument()
    expect(screen.getByText('Start a new conversation to see it here.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New session' })).toBeInTheDocument()
  })

  it('omits optional slots when they are not supplied', () => {
    render(<EmptyState title="No sessions yet" />)

    expect(screen.queryByLabelText('Empty sessions')).not.toBeInTheDocument()
    expect(screen.queryByText('Start a new conversation to see it here.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New session' })).not.toBeInTheDocument()
  })
})
