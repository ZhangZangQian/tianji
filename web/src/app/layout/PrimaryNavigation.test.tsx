import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'

import '@/shared/i18n'

import { PrimaryNavigation } from './PrimaryNavigation'

it('keeps the six global destinations in their established order', () => {
  render(
    <MemoryRouter initialEntries={['/workspace']}>
      <PrimaryNavigation collapsed={false} onToggle={vi.fn()} />
    </MemoryRouter>,
  )

  expect(screen.getByText('Tianji')).toBeInTheDocument()
  const links = screen.getAllByRole('link')
  expect(links.map((link) => link.textContent)).toEqual([
    'Workspace',
    'Sessions',
    'Operations',
    'Approvals',
    'Incidents',
    'Administration',
  ])
  expect(screen.getByRole('navigation', { name: /primary/i })).toHaveClass('tj-nav')
  expect(screen.getByRole('link', { name: 'Workspace' })).toHaveAttribute('aria-current', 'page')
})

it('keeps accessible labels when the desktop rail is collapsed', () => {
  render(
    <MemoryRouter initialEntries={['/incidents']}>
      <PrimaryNavigation collapsed onToggle={vi.fn()} />
    </MemoryRouter>,
  )

  expect(screen.getByRole('link', { name: 'Incidents' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('button', { name: /expand navigation/i })).toBeInTheDocument()
})
