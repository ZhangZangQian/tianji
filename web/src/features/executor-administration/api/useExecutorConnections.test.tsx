import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { queryClient } from '@/app/query-client'
import { executorKeys } from '@/entities/executor/api/executors'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { useExecutorConnections } from './useExecutorConnections'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

function Consumer() {
  const query = useExecutorConnections()
  return <output>{query.data?.[0]?.cluster_id ?? (query.isLoading ? 'loading' : 'empty')}</output>
}

describe('useExecutorConnections', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('uses the stable executor cache key without persisting the bearer token', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([{
      cluster_id: 'payments-prod',
      executor_id: null,
      connected: false,
      connected_at: null,
      last_heartbeat_at: null,
    }]))
    vi.stubGlobal('fetch', fetchMock)
    useAuthStore.getState().setToken('memory-only-token')

    render(
      <QueryClientProvider client={queryClient}>
        <Consumer />
      </QueryClientProvider>,
    )

    expect(await screen.findByText('payments-prod')).toBeInTheDocument()
    const query = queryClient.getQueryCache().find({ queryKey: executorKeys.all })
    expect(query?.queryKey).toEqual(executorKeys.all)
    expect(JSON.stringify(query?.queryKey)).not.toContain('memory-only-token')
    expect(JSON.stringify(query?.state.data)).not.toContain('memory-only-token')
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization')).toBe(
      'Bearer memory-only-token',
    )
  })

  it('does not request executor connections without an authenticated actor', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    render(
      <QueryClientProvider client={queryClient}>
        <Consumer />
      </QueryClientProvider>,
    )

    await waitFor(() => expect(fetchMock).not.toHaveBeenCalled())
    expect(screen.getByText('empty')).toBeInTheDocument()
  })
})
