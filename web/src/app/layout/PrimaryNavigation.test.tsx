import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'

import '@/shared/i18n'

import { PrimaryNavigation } from './PrimaryNavigation'

it('keeps the six global destinations in their established order with stroke icons', () => {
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
  const nav = screen.getByRole('navigation', { name: /primary/i })
  expect(nav).toHaveClass('tj-nav')
  expect(nav.querySelectorAll('.tj-nav__icon svg[aria-hidden="true"]')).toHaveLength(6)
  expect(nav.querySelector('img')).not.toBeInTheDocument()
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
