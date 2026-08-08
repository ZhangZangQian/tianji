import { afterEach, describe, expect, it, vi } from 'vitest'

import { getWorkspaceTargets } from './workspace-targets'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('workspace target transport', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads selectable targets with the bearer token only in the authorization header', async () => {
    const payload = {
      environments: [{ name: 'prod' }],
      clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
      namespaces: ['payments'],
      allow_custom_environment: false,
      allow_custom_namespaces: false,
    }
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(payload))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getWorkspaceTargets('memory-only-token')).resolves.toEqual(payload)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, request] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(path).toBe('/v1/workspace/targets')
    expect(path).not.toContain('memory-only-token')
    expect(request.body).toBeUndefined()
    expect(new Headers(request.headers).get('Authorization')).toBe('Bearer memory-only-token')
  })
})
