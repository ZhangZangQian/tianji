import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { ExecutorConnections } from './ExecutorConnections'

function jsonResponse(
  value: unknown,
  init: { status?: number; statusText?: string } = {},
): Response {
  return new Response(JSON.stringify(value), {
    status: init.status,
    statusText: init.statusText,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderFeature() {
  useAuthStore.getState().setToken('memory-only-token')
  return render(
    <AppProviders>
      <ExecutorConnections />
    </AppProviders>,
  )
}

describe('ExecutorConnections', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('renders connected and disconnected executor details', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse([
      {
        cluster_id: 'payments-prod',
        executor_id: 'executor-7',
        connected: true,
        connected_at: '2026-08-05T01:02:03Z',
        last_heartbeat_at: '2026-08-05T01:02:33Z',
      },
      {
        cluster_id: 'search-stage',
        executor_id: null,
        connected: false,
        connected_at: null,
        last_heartbeat_at: null,
      },
    ])))

    const { container } = renderFeature()

    expect(await screen.findByText('payments-prod')).toBeInTheDocument()
    expect(screen.getByText('executor-7')).toBeInTheDocument()
    expect(screen.getByText('Connected')).toBeInTheDocument()
    expect(screen.getByText('Disconnected')).toBeInTheDocument()
    expect(screen.getByText('2026-08-05 01:02:03')).toBeInTheDocument()
    expect(screen.getByText('2026-08-05 01:02:33')).toBeInTheDocument()
    expect(screen.getByText('Not assigned')).toBeInTheDocument()
    expect(screen.getAllByText('Never')).toHaveLength(2)
    expect(screen.queryByText('memory-only-token')).not.toBeInTheDocument()
    expect(container.querySelector('table')).toHaveStyle({ width: '760px' })
  })

  it('shows an explicit loading state while the request is pending', () => {
    vi.stubGlobal('fetch', vi.fn().mockReturnValue(new Promise<Response>(() => undefined)))

    renderFeature()

    expect(screen.getByLabelText('Loading executor connections')).toBeInTheDocument()
    expect(screen.getByText('Loading executor connections…')).toBeInTheDocument()
  })

  it('shows the safe API error detail when loading fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(jsonResponse(
      { detail: 'Executor registry unavailable' },
      { status: 503, statusText: 'Unavailable' },
    ))))

    renderFeature()

    expect(await screen.findByRole('alert', undefined, { timeout: 3_000 })).toHaveTextContent(
      'Executor registry unavailable',
    )
  })

  it('shows an explicit empty state when no executors are reported', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse([])))

    renderFeature()

    expect(await screen.findByText('No executor connections reported.')).toBeInTheDocument()
  })
})
