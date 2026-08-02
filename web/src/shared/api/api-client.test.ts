import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from './ApiError'
import { apiRequest } from './api-client'

describe('apiRequest', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('adds the bearer token without persisting it', async () => {
    const localStorageWrite = vi.spyOn(Storage.prototype, 'setItem')
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ subject: 'operator-1' }), {
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await apiRequest<{ subject: string }>('/v1/me', {
      token: 'secret-token',
    })

    expect(result).toEqual({ subject: 'operator-1' })
    const [path, request] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(path).toBe('/v1/me')
    expect(new Headers(request.headers).get('Authorization')).toBe('Bearer secret-token')
    expect(localStorageWrite).not.toHaveBeenCalled()
    expect(window.localStorage).toHaveLength(0)
    expect(window.sessionStorage).toHaveLength(0)
  })

  it('throws a typed error with safe server detail', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Forbidden', internal: 'do not expose' }), {
          status: 403,
          headers: {
            'Content-Type': 'application/json',
            'X-Request-ID': 'request-123',
          },
        }),
      ),
    )

    await expect(apiRequest('/v1/admin/clusters', { token: 'secret-token' })).rejects.toEqual(
      new ApiError(403, 'Forbidden', 'request-123'),
    )
  })

  it('forwards cancellation to fetch', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetchMock)
    const controller = new AbortController()

    await apiRequest('/v1/runs/run-1/cancel', {
      method: 'POST',
      signal: controller.signal,
      token: 'secret-token',
    })

    expect((fetchMock.mock.calls[0]?.[1] as RequestInit).signal).toBe(controller.signal)
  })
})
