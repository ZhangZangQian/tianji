import { afterEach, describe, expect, it, vi } from 'vitest'

import { getAdminExecutors } from './executors'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('executor administration transport', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads executor connections with the bearer token only in the authorization header', async () => {
    const payload = [{
      cluster_id: 'payments-prod',
      executor_id: 'executor-7',
      connected: true,
      connected_at: '2026-08-05T01:02:03Z',
      last_heartbeat_at: '2026-08-05T01:02:33Z',
    }]
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(payload))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getAdminExecutors('memory-only-token')).resolves.toEqual(payload)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, request] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(path).toBe('/v1/admin/executors')
    expect(path).not.toContain('memory-only-token')
    expect(request.body).toBeUndefined()
    expect(new Headers(request.headers).get('Authorization')).toBe('Bearer memory-only-token')
  })
})
