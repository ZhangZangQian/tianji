import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { AdminPage } from './AdminPage'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
}

describe('AdminPage', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('loads authenticated catalogs in the app without placing the bearer token in navigation', async () => {
    useAuthStore.getState().setToken('memory-only-token')
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer memory-only-token')
      if (path === '/v1/admin/clusters') return Promise.resolve(jsonResponse([{ id: 'cluster-1', name: 'Payments' }]))
      if (path === '/v1/admin/models') return Promise.resolve(jsonResponse([{ id: 'model-1', provider: 'openai', model: 'gpt-5' }]))
      if (path === '/v1/admin/skills') return Promise.resolve(jsonResponse([{ name: 'triage', description: 'Triage incidents' }]))
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <AppProviders>
        <AdminPage />
      </AppProviders>,
    )

    expect(await screen.findByText('Payments')).toBeInTheDocument()
    expect(screen.getByText('openai · gpt-5')).toBeInTheDocument()
    expect(screen.getByText('triage · Triage incidents')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })
})
