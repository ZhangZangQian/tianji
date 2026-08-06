import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'

import { AppShell } from './AppShell'

function renderShell() {
  return render(
    <MemoryRouter>
      <AppShell content={<p>Route content</p>} />
    </MemoryRouter>,
  )
}

it('provides accessible primary navigation and manual collapse', async () => {
  const user = userEvent.setup()
  renderShell()

  const navigation = screen.getByRole('navigation', { name: /primary/i })
  const sider = navigation.closest('aside')
  expect(sider).toHaveStyle({ width: '240px' })
  expect(screen.getByRole('link', { name: 'Workspace' })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: /collapse navigation/i }))

  expect(sider).toHaveStyle({ width: '64px' })
  expect(screen.getByRole('button', { name: /expand navigation/i })).toBeInTheDocument()
})

it('collapses at the Ant Design lg breakpoint', () => {
  const listeners: Array<(event: MediaQueryListEvent) => void> = []
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: (listener: (event: MediaQueryListEvent) => void) => listeners.push(listener),
    removeListener: vi.fn(),
    addEventListener: (_event: string, listener: (event: MediaQueryListEvent) => void) =>
      listeners.push(listener),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }))
  renderShell()

  act(() => {
    for (const listener of listeners) listener({ matches: true } as MediaQueryListEvent)
  })

  expect(screen.getByRole('navigation', { name: /primary/i }).closest('aside')).toHaveStyle({
    width: '64px',
  })
})

it('places route content in the main content column', () => {
  renderShell()

  const main = screen.getByRole('main')
  const routeContent = screen.getByText('Route content')

  expect(routeContent.parentElement).toBeInstanceOf(HTMLDivElement)
  expect(routeContent.parentElement?.parentElement).toBe(main)
})
