import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import type { SkillManagement } from '@/entities/skill/model/types'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { SkillAdministration } from './SkillAdministration'

const installed = {
  id: 'installed-safe',
  name: 'safe',
  digest: 'abcdef1234567890',
  version: 'abcdef1234567890',
  description: 'Use safely.',
  created_at: '2026-08-04T12:30:00Z',
  enabled: false,
  assignment_id: null,
}

function management(overrides: Partial<SkillManagement> = {}): SkillManagement {
  return {
    profile: 'default',
    reference: [{ name: 'triage', description: 'Built-in triage.' }],
    installed: [],
    ...overrides,
  }
}

function jsonResponse(value: unknown, init?: ResponseInit): Response {
  return new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' }, ...init })
}

function renderFeature() {
  return render(
    <AppProviders>
      <SkillAdministration />
    </AppProviders>,
  )
}

describe('SkillAdministration', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('loads default management data without placing its memory token in the URL', async () => {
    useAuthStore.getState().setToken('memory-only-token')
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer memory-only-token')
      expect(path).toBe('/v1/admin/skills?profile=default')
      return Promise.resolve(jsonResponse(management()))
    })
    vi.stubGlobal('fetch', fetchMock)

    renderFeature()

    expect(await screen.findByText('triage')).toBeInTheDocument()
    expect(screen.getByText('Built-in triage.')).toBeInTheDocument()
    expect(screen.getByText('Built-in, read-only reference Skills')).toBeInTheDocument()
    expect(screen.getByText('Skills for Agent profile default')).toBeInTheDocument()
    expect(screen.getByLabelText('Agent profile')).toHaveValue('default')
    expect(fetchMock.mock.calls[0]?.[0]).not.toContain('memory-only-token')
  })

  it('removes the previous profile rows while a newly selected valid profile is pending', async () => {
    useAuthStore.getState().setToken('memory-only-token')
    let resolveProfile: ((response: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') return Promise.resolve(jsonResponse(management({ installed: [installed] })))
      if (path === '/v1/admin/skills?profile=profile_2') {
        return new Promise<Response>((resolve) => { resolveProfile = resolve })
      }
      throw new Error(`Unexpected request: ${path}`)
    }))

    renderFeature()
    expect(await screen.findByText('safe')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Agent profile'), { target: { value: 'profile_2' } })

    await waitFor(() => expect(resolveProfile).toBeTypeOf('function'))
    expect(screen.queryByText('safe')).not.toBeInTheDocument()
    act(() => resolveProfile?.(jsonResponse(management({ profile: 'profile_2' }))))
    expect(
      await screen.findByText('No organization Skills installed. Use Install Skill to add the first package.'),
    ).toBeInTheDocument()
  })

  it('renders an initial management read failure with a retry instead of an empty catalog', async () => {
    const user = userEvent.setup()
    let reads = 0
    useAuthStore.getState().setToken('memory-only-token')
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string) => {
      if (path !== '/v1/admin/skills?profile=default') throw new Error(`Unexpected request: ${path}`)
      reads += 1
      if (reads <= 2) {
        return Promise.resolve(jsonResponse(
          { detail: 'Skill catalog unavailable' },
          { status: 503, statusText: 'Unavailable' },
        ))
      }
      return Promise.resolve(jsonResponse(management({
        reference: [{ name: 'recovered', description: 'Recovered catalog.' }],
      })))
    }))

    renderFeature()

    expect(await screen.findByRole('alert', {}, { timeout: 5_000 })).toHaveTextContent(
      'Skill catalog unavailable',
    )
    expect(screen.queryByText(/No organization Skills installed/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry Skill management' }))
    expect(await screen.findByText('recovered')).toBeInTheDocument()
  })

  it('uploads the raw ZIP, closes on success, and renders the refetched disabled version', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-only-token')
    let reads = 0
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/admin/skills?profile=default') {
        reads += 1
        return Promise.resolve(jsonResponse(management({ installed: reads === 1 ? [] : [installed] })))
      }
      if (path === '/v1/admin/skills/install') {
        expect(init?.body).toBeInstanceOf(File)
        expect(init?.body).toBeTruthy()
        return Promise.resolve(jsonResponse({ name: 'safe', digest: installed.digest, version: installed.version }))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderFeature()
    await screen.findByText('triage')

    await user.click(screen.getByRole('button', { name: 'Install Skill' }))
    const zip = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })
    await user.upload(screen.getByLabelText('Skill package ZIP file'), zip)
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Install Skill' }))

    expect(await screen.findByText('Installed safe (abcdef12)')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Enable safe version abcdef12' })).toBeInTheDocument()
    expect(fetchMock.mock.calls.find(([path]) => path === '/v1/admin/skills/install')?.[1]?.body).toMatchObject({
      name: 'safe.zip',
      size: zip.size,
    })
  })

  it('keeps only the upgraded version pending and renders the refetched enabled replacement', async () => {
    const user = userEvent.setup()
    const olderVersion = {
      ...installed,
      id: 'installed-safe-old',
      digest: '1111111122222222',
      version: '1111111122222222',
      enabled: true,
      assignment_id: 'assignment-old',
    }
    let resolveUpgrade: ((response: Response) => void) | undefined
    let reads = 0
    useAuthStore.getState().setToken('memory-only-token')
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') {
        reads += 1
        return Promise.resolve(jsonResponse(management({
          installed: reads === 1
            ? [olderVersion, installed]
            : [{ ...olderVersion, enabled: false, assignment_id: null }, { ...installed, enabled: true, assignment_id: 'assignment-new' }],
        })))
      }
      if (path === '/v1/admin/skills/safe/upgrade?profile=default') {
        return new Promise<Response>((resolve) => { resolveUpgrade = resolve })
      }
      throw new Error(`Unexpected request: ${path}`)
    }))
    renderFeature()

    await user.click(await screen.findByRole('button', { name: 'Upgrade safe version abcdef12' }))
    expect(screen.getByText('Skill: safe')).toBeInTheDocument()
    await user.upload(screen.getByLabelText('Skill package ZIP file'), new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Upgrade Skill' }))

    await waitFor(() => expect(resolveUpgrade).toBeTypeOf('function'))
    expect(screen.getByRole('button', { name: 'Upgrade safe version abcdef12' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Upgrade safe version 11111111' })).not.toBeDisabled()

    act(() => resolveUpgrade?.(jsonResponse({ id: 'assignment-new', installed_skill_id: installed.id, profile: 'default', enabled: true })))
    expect(await screen.findByText('Upgraded safe')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Disable safe version abcdef12' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enable safe version 11111111' })).toBeInTheDocument()
  })

  it('submits an open upgrade for the profile that selected its version', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-only-token')
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') return Promise.resolve(jsonResponse(management()))
      if (path === '/v1/admin/skills?profile=profile-a') return Promise.resolve(jsonResponse(management({ profile: 'profile-a', installed: [installed] })))
      if (path === '/v1/admin/skills?profile=profile-b') return Promise.resolve(jsonResponse(management({ profile: 'profile-b' })))
      if (path.startsWith('/v1/admin/skills/safe/upgrade?profile=')) {
        return Promise.resolve(jsonResponse({ id: 'assignment-a', installed_skill_id: installed.id, profile: 'profile-a', enabled: true }))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderFeature()

    await screen.findByText('triage')
    await user.clear(screen.getByLabelText('Agent profile'))
    await user.type(screen.getByLabelText('Agent profile'), 'profile-a')
    await user.click(await screen.findByRole('button', { name: 'Upgrade safe version abcdef12' }))
    expect(screen.getByText('Profile: profile-a')).toBeInTheDocument()

    await user.clear(screen.getByLabelText('Agent profile'))
    await user.type(screen.getByLabelText('Agent profile'), 'profile-b')
    await screen.findByText('Installed versions for profile-b')
    expect(screen.getByText('Profile: profile-a')).toBeInTheDocument()
    await user.upload(screen.getByLabelText('Skill package ZIP file'), new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Upgrade Skill' }))

    await waitFor(() => expect(fetchMock.mock.calls.map(([path]) => path)).toContain('/v1/admin/skills/safe/upgrade?profile=profile-a'))
    expect(fetchMock.mock.calls.map(([path]) => path)).not.toContain('/v1/admin/skills/safe/upgrade?profile=profile-b')
  })

  it('sends the selected profile for enable and disable and only refetches Skill data', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-only-token')
    let reads = 0
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') {
        reads += 1
        return Promise.resolve(jsonResponse(management({ installed: [{ ...installed, enabled: reads === 2, assignment_id: reads === 2 ? 'assignment-1' : null }] })))
      }
      if (path === '/v1/admin/skills/safe/abcdef1234567890/enable?profile=default') {
        return Promise.resolve(jsonResponse({ id: 'assignment-1', installed_skill_id: installed.id, profile: 'default', enabled: true }))
      }
      if (path === '/v1/admin/skills/safe/abcdef1234567890/disable?profile=default') {
        return Promise.resolve(jsonResponse({ id: 'assignment-1', installed_skill_id: installed.id, profile: 'default', enabled: false }))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderFeature()
    await user.click(await screen.findByRole('button', { name: 'Enable safe version abcdef12' }))

    expect(await screen.findByText('Enabled')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Disable safe version abcdef12' }))
    await user.click(
      within(screen.getByRole('dialog', { name: 'Disable safe version abcdef12' })).getByRole(
        'button',
        { name: 'Disable' },
      ),
    )
    expect(await screen.findByText('Disabled')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(5)
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
      '/v1/admin/skills?profile=default',
      '/v1/admin/skills/safe/abcdef1234567890/enable?profile=default',
      '/v1/admin/skills?profile=default',
      '/v1/admin/skills/safe/abcdef1234567890/disable?profile=default',
      '/v1/admin/skills?profile=default',
    ])
  })

  it('keeps a failed upload open with its selected file and safe server error', async () => {
    const user = userEvent.setup()
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    useAuthStore.getState().setToken('memory-only-token')
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') return Promise.resolve(jsonResponse(management()))
      if (path === '/v1/admin/skills/install') return Promise.resolve(jsonResponse({ detail: 'Archive is not accepted' }, { status: 422, statusText: 'Unprocessable' }))
      throw new Error(`Unexpected request: ${path}`)
    }))
    renderFeature()
    await screen.findByText('triage')

    await user.click(screen.getByRole('button', { name: 'Install Skill' }))
    await user.upload(screen.getByLabelText('Skill package ZIP file'), new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Install Skill' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Archive is not accepted')
    expect(screen.getByText('safe.zip')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(consoleError).not.toHaveBeenCalled()
  })

  it('shows a mutation refetch failure instead of reporting install success', async () => {
    const user = userEvent.setup()
    let reads = 0
    useAuthStore.getState().setToken('memory-only-token')
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/admin/skills?profile=default') {
        reads += 1
        if (reads === 1) return Promise.resolve(jsonResponse(management()))
        return Promise.resolve(jsonResponse(
          { detail: 'Skill catalog refresh failed' },
          { status: 503, statusText: 'Unavailable' },
        ))
      }
      if (path === '/v1/admin/skills/install') {
        return Promise.resolve(jsonResponse({ name: 'safe', digest: installed.digest, version: installed.version }))
      }
      throw new Error(`Unexpected request: ${path}`)
    }))
    renderFeature()
    await screen.findByText('triage')

    await user.click(screen.getByRole('button', { name: 'Install Skill' }))
    const zip = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })
    await user.upload(screen.getByLabelText('Skill package ZIP file'), zip)
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Install Skill' }))

    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent(
      'Skill catalog refresh failed',
    )
    expect(screen.getByText('safe.zip')).toBeInTheDocument()
    expect(screen.queryByText('Installed safe (abcdef12)')).not.toBeInTheDocument()
  })

  it('clears organization Skill rows and the selected package before a replacement token resolves', async () => {
    const user = userEvent.setup()
    let resolveActorB: ((response: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      const authorization = new Headers(init?.headers).get('Authorization')
      if (path === '/v1/admin/skills?profile=default' && authorization === 'Bearer actor-a') {
        return Promise.resolve(jsonResponse(management({ installed: [installed] })))
      }
      if (path === '/v1/admin/skills?profile=default' && authorization === 'Bearer actor-b') {
        return new Promise<Response>((resolve) => { resolveActorB = resolve })
      }
      throw new Error(`Unexpected request: ${path}`)
    }))
    useAuthStore.getState().setToken('actor-a')
    renderFeature()
    expect(await screen.findByText('safe')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Install Skill' }))
    await user.upload(screen.getByLabelText('Skill package ZIP file'), new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' }))
    expect(screen.getByText('safe.zip')).toBeInTheDocument()

    useAuthStore.getState().setToken('actor-b')
    await waitFor(() => expect(resolveActorB).toBeTypeOf('function'))
    expect(screen.queryByText('safe')).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    act(() => resolveActorB?.(jsonResponse(management({ reference: [{ name: 'actor-b', description: 'Actor B Skill' }] }))))
    expect(await screen.findByText('actor-b')).toBeInTheDocument()
  })
})
