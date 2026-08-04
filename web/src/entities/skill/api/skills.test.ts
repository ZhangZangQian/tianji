import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  getSkillManagement,
  installSkill,
  setSkillEnabled,
  upgradeSkill,
} from './skills'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Skill administration transport', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads profile management without placing the bearer token in the URL', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        profile: 'default',
        reference: [{ name: 'triage', description: 'Triage incidents' }],
        installed: [],
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getSkillManagement('memory-only-token', 'default')

    expect(fetchMock).toHaveBeenCalledWith(
      '/v1/admin/skills?profile=default',
      expect.objectContaining({ headers: expect.any(Headers) }),
    )
    expect(fetchMock.mock.calls[0]?.[0]).not.toContain('memory-only-token')
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization')).toBe(
      'Bearer memory-only-token',
    )
  })

  it('uploads ZIP bytes directly and encodes assignment mutation endpoints', async () => {
    const zipFile = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ name: 'safe-skill', digest: 'digest_1', version: '1.0.0' }))
      .mockResolvedValueOnce(
        jsonResponse({
          id: 'assignment-1',
          installed_skill_id: 'installed-1',
          profile: 'profile_1',
          enabled: true,
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          id: 'assignment-1',
          installed_skill_id: 'installed-1',
          profile: 'profile_1',
          enabled: false,
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          id: 'assignment-2',
          installed_skill_id: 'installed-2',
          profile: 'profile_1',
          enabled: true,
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await installSkill('memory-only-token', zipFile)
    await setSkillEnabled('memory-only-token', {
      name: 'safe-skill',
      digest: 'digest_1',
      profile: 'profile_1',
      enabled: true,
    })
    await setSkillEnabled('memory-only-token', {
      name: 'safe-skill',
      digest: 'digest_1',
      profile: 'profile_1',
      enabled: false,
    })
    await upgradeSkill('memory-only-token', {
      name: 'safe-skill',
      profile: 'profile_1',
      file: zipFile,
    })

    expect(fetchMock.mock.calls[0]?.[0]).toBe('/v1/admin/skills/install')
    expect(fetchMock.mock.calls[0]?.[1]?.body).toBe(zipFile)
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization')).toBe(
      'Bearer memory-only-token',
    )
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Content-Type')).toBeNull()
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      '/v1/admin/skills/safe-skill/digest_1/enable?profile=profile_1',
    )
    expect(fetchMock.mock.calls[2]?.[0]).toBe(
      '/v1/admin/skills/safe-skill/digest_1/disable?profile=profile_1',
    )
    expect(fetchMock.mock.calls[3]?.[0]).toBe('/v1/admin/skills/safe-skill/upgrade?profile=profile_1')
    expect(fetchMock.mock.calls[3]?.[1]?.body).toBe(zipFile)
    expect(new Headers(fetchMock.mock.calls[3]?.[1]?.headers).get('Content-Type')).toBeNull()
  })
})
