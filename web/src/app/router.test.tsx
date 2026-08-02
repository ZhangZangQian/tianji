import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { RouterProvider } from 'react-router'

import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { AppProviders } from './providers'
import { createWorkbenchRouter } from './router'

function renderRoute(path: string) {
  return render(
    <AppProviders>
      <RouterProvider router={createWorkbenchRouter([path])} />
    </AppProviders>,
  )
}

describe('workbench routes', () => {
  afterEach(() => useAuthStore.getState().clearToken())

  it('redirects the root route to the workspace', async () => {
    renderRoute('/')

    expect(await screen.findByRole('heading', { name: 'Agent workspace' })).toBeInTheDocument()
  })

  it.each([
    ['/workspace', 'Agent workspace'],
    ['/sessions', 'Sessions'],
    ['/operations', 'Operations'],
    ['/approvals', 'Approvals'],
    ['/incidents', 'Incidents'],
  ])('renders the %s route shell', async (path, heading) => {
    renderRoute(path)

    expect(await screen.findByRole('heading', { name: heading })).toBeInTheDocument()
  })

  it('shows purposeful later-milestone states without fake rows', async () => {
    renderRoute('/operations')

    expect(await screen.findByText(/available in a later milestone/i)).toBeInTheDocument()
    expect(screen.queryByRole('row')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /return to workspace/i })).toHaveAttribute(
      'href',
      '/workspace',
    )
  })

  it('guards the administrator catalog shell with an authenticated session', async () => {
    renderRoute('/admin')

    expect(
      await screen.findByRole('heading', { name: /administrator access required/i }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /cluster catalog/i })).not.toBeInTheDocument()
  })

  it('renders administrator catalog links when a token is present', async () => {
    useAuthStore.getState().setToken('opaque-token')
    renderRoute('/admin')

    expect(await screen.findByRole('heading', { name: 'Administration' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /cluster catalog/i })).toHaveAttribute(
      'href',
      '/v1/admin/clusters',
    )
  })
})
