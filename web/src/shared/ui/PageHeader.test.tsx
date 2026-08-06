import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PageHeader } from './PageHeader'

describe('PageHeader', () => {
  it('renders the supplied title as the page heading', () => {
    render(<PageHeader id="sessions-title" title="Sessions" />)

    expect(screen.getByRole('heading', { level: 1, name: 'Sessions' })).toHaveAttribute('id', 'sessions-title')
  })

  it('renders the supplied subtitle', () => {
    render(<PageHeader title="Sessions" subtitle="Past agent runs" />)

    expect(screen.getByText('Past agent runs')).toBeInTheDocument()
  })

  it('renders supplied actions', () => {
    render(<PageHeader title="Sessions" actions={<button>New session</button>} />)

    expect(screen.getByRole('button', { name: 'New session' })).toBeInTheDocument()
  })

  it('renders the supplied breadcrumb', () => {
    render(<PageHeader title="Sessions" breadcrumb={<nav>Home / Sessions</nav>} />)

    expect(screen.getByRole('navigation', { name: '' })).toHaveTextContent('Home / Sessions')
  })

  it('omits the subtitle block when no subtitle is supplied', () => {
    const { container } = render(<PageHeader title="Sessions" />)

    expect(container.querySelector('p')).toBeNull()
  })
})
