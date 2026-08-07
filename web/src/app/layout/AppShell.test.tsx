import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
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
  const shell = screen.getByTestId('app-shell')
  expect(shell).not.toHaveClass('tj-app-shell--collapsed')
  expect(sider).toHaveClass('tj-sidebar')
  expect(screen.getByRole('link', { name: 'Workspace' })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: /collapse navigation/i }))

  expect(shell).toHaveClass('tj-app-shell--collapsed')
  expect(screen.getByRole('button', { name: /expand navigation/i })).toBeInTheDocument()
})

it('keeps route content inside the responsive Agentic shell', () => {
  renderShell()

  expect(screen.getByTestId('app-shell')).toHaveClass('tj-app-shell')
  expect(screen.getByRole('banner')).toHaveClass('tj-topbar')
  expect(screen.getByRole('main')).toHaveTextContent('Route content')
})
