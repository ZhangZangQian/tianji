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
      if (path === '/v1/admin/executors') {
        return Promise.resolve(jsonResponse([{
          cluster_id: 'payments-prod',
          executor_id: 'executor-7',
          connected: true,
          connected_at: '2026-08-05T01:02:03Z',
          last_heartbeat_at: '2026-08-05T01:02:33Z',
        }]))
      }
      if (path === '/v1/admin/skills?profile=default') {
        return Promise.resolve(jsonResponse({
          profile: 'default',
          reference: [{ name: 'triage', description: 'Triage incidents' }],
          installed: [],
        }))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <AppProviders>
        <AdminPage />
      </AppProviders>,
    )

    expect(screen.getByRole('heading', { level: 1, name: 'Administration' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Administration' })).toBeInTheDocument()
    expect(await screen.findByText('Payments')).toBeInTheDocument()
    expect(screen.getByText('openai · gpt-5')).toBeInTheDocument()
    expect(screen.getByText('payments-prod')).toBeInTheDocument()
    expect(screen.getByText('executor-7')).toBeInTheDocument()
    expect(screen.getByText('Connected')).toBeInTheDocument()
    expect(screen.getByText('triage')).toBeInTheDocument()
    expect(screen.getByText('Triage incidents')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Install Skill' })).toBeInTheDocument()
    expect(screen.getByText(/Skill lifecycle management/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('removes actor A catalog data before actor B pending queries render', async () => {
    const actorBResponses = new Map<string, (response: Response) => void>()
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      const actor = new Headers(init?.headers).get('Authorization')
      if (actor === 'Bearer actor-a') {
        if (path === '/v1/admin/clusters') return Promise.resolve(jsonResponse([{ id: 'a-1', name: 'Actor A cluster' }]))
        if (path === '/v1/admin/models') return Promise.resolve(jsonResponse([{ id: 'a-2', provider: 'actor-a', model: 'model-a' }]))
        if (path === '/v1/admin/executors') {
          return Promise.resolve(jsonResponse([{
            cluster_id: 'actor-a-executor-cluster',
            executor_id: 'actor-a-executor',
            connected: true,
            connected_at: '2026-08-05T01:02:03Z',
            last_heartbeat_at: '2026-08-05T01:02:33Z',
          }]))
        }
        if (path === '/v1/admin/skills?profile=default') {
          return Promise.resolve(jsonResponse({
            profile: 'default',
            reference: [{ name: 'actor-a', description: 'Actor A skill' }],
            installed: [],
          }))
        }
      }
      if (actor === 'Bearer actor-b') {
        return new Promise<Response>((resolve) => actorBResponses.set(path, resolve))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    useAuthStore.getState().setToken('actor-a')
    render(
      <AppProviders>
        <AdminPage />
      </AppProviders>,
    )

    expect(await screen.findByText('Actor A cluster')).toBeInTheDocument()
    useAuthStore.getState().setToken('actor-b')

    await vi.waitFor(() => expect(actorBResponses.size).toBe(4))
    expect(screen.queryByText('Actor A cluster')).not.toBeInTheDocument()
    expect(screen.queryByText('actor-a · model-a')).not.toBeInTheDocument()
    expect(screen.queryByText('Actor A skill')).not.toBeInTheDocument()
    expect(screen.queryByText('actor-a-executor')).not.toBeInTheDocument()

    actorBResponses.get('/v1/admin/clusters')?.(jsonResponse([{ id: 'b-1', name: 'Actor B cluster' }]))
    actorBResponses.get('/v1/admin/models')?.(jsonResponse([{ id: 'b-2', provider: 'actor-b', model: 'model-b' }]))
    actorBResponses.get('/v1/admin/executors')?.(jsonResponse([{
      cluster_id: 'actor-b-executor-cluster',
      executor_id: 'actor-b-executor',
      connected: true,
      connected_at: '2026-08-05T02:02:03Z',
      last_heartbeat_at: '2026-08-05T02:02:33Z',
    }]))
    actorBResponses.get('/v1/admin/skills?profile=default')?.(jsonResponse({
      profile: 'default',
      reference: [{ name: 'actor-b', description: 'Actor B skill' }],
      installed: [],
    }))
    expect(await screen.findByText('Actor B cluster')).toBeInTheDocument()
    expect(screen.getByText('actor-b-executor')).toBeInTheDocument()
  })
})
