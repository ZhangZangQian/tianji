import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { queryClient } from '@/app/query-client'
import { skillKeys } from '@/entities/skill/api/skills'
import type { SkillManagement } from '@/entities/skill/model/types'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import {
  useInstallSkill,
  useSetSkillEnabled,
  useSkillManagement,
  useUpgradeSkill,
} from './useSkillAdministration'

const management: SkillManagement = {
  profile: 'default',
  reference: [{ name: 'triage', description: 'Triage incidents' }],
  installed: [],
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderWithQueryClient(children: ReactNode) {
  return render(<QueryClientProvider client={queryClient}>{children}</QueryClientProvider>)
}

function ManagementConsumer() {
  const managementQuery = useSkillManagement('default')
  return <output data-testid="management">{managementQuery.data?.reference[0]?.name ?? 'pending'}</output>
}

function ActiveNonSkillQueries() {
  useQuery({
    queryKey: ['admin', 'clusters'],
    queryFn: () => new Promise<never>(() => undefined),
  })
  useQuery({
    queryKey: ['admin', 'models'],
    queryFn: () => new Promise<never>(() => undefined),
  })
  return null
}

function MutationConsumer() {
  const managementQuery = useSkillManagement('default')
  const install = useInstallSkill()
  const setEnabled = useSetSkillEnabled()
  const upgrade = useUpgradeSkill()
  const file = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })
  const pending = install.isPending || setEnabled.isPending || upgrade.isPending

  return (
    <>
      <ActiveNonSkillQueries />
      <output data-testid="management">{managementQuery.data?.profile ?? 'pending'}</output>
      <output data-testid="mutation-state">{pending ? 'pending' : 'idle'}</output>
      <button type="button" onClick={() => install.mutate(file)}>Install</button>
      <button
        type="button"
        onClick={() => setEnabled.mutate({ name: 'safe-skill', digest: 'digest_1', profile: 'profile_1', enabled: true })}
      >
        Enable
      </button>
      <button
        type="button"
        onClick={() => upgrade.mutate({ name: 'safe-skill', profile: 'profile_1', file })}
      >
        Upgrade
      </button>
    </>
  )
}

describe('Skill administration hooks', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('uses a stable profile cache key and clears actor A Skill data before actor B resolves', async () => {
    let resolveActorB: ((response: Response) => void) | undefined
    const actorBManagement: SkillManagement = {
      ...management,
      reference: [{ name: 'actor-b', description: 'Actor B Skill' }],
    }
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      const actor = new Headers(init?.headers).get('Authorization')
      if (path === '/v1/admin/skills?profile=default' && actor === 'Bearer actor-a') {
        return Promise.resolve(jsonResponse(management))
      }
      if (path === '/v1/admin/skills?profile=default' && actor === 'Bearer actor-b') {
        return new Promise<Response>((resolve) => {
          resolveActorB = resolve
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    useAuthStore.getState().setToken('actor-a')

    renderWithQueryClient(<ManagementConsumer />)

    expect(await screen.findByText('triage')).toBeInTheDocument()
    const query = queryClient.getQueryCache().find({ queryKey: skillKeys.management('default') })
    expect(query?.queryKey).toEqual(skillKeys.management('default'))
    expect(JSON.stringify(query?.queryKey)).not.toContain('actor-a')
    expect(queryClient.getQueryData(skillKeys.management('default'))).toEqual(management)

    useAuthStore.getState().setToken('actor-b')

    await waitFor(() => expect(resolveActorB).toBeTypeOf('function'))
    expect(screen.getByTestId('management')).toHaveTextContent('pending')
    expect(queryClient.getQueryData(skillKeys.management('default'))).toBeUndefined()

    act(() => resolveActorB?.(jsonResponse(actorBManagement)))
    expect(await screen.findByText('actor-b')).toBeInTheDocument()
  })

  it('keeps each successful Skill mutation pending through its real Skill-only invalidation refetch', async () => {
    const user = userEvent.setup()
    const refetchResponses: Array<(response: Response) => void> = []
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/admin/skills?profile=default') {
        if (fetchMock.mock.calls.filter(([requestPath]) => requestPath === path).length === 1) {
          return Promise.resolve(jsonResponse(management))
        }
        return new Promise<Response>((resolve) => refetchResponses.push(resolve))
      }
      if (new Headers(init?.headers).get('Authorization') !== 'Bearer memory-only-token') {
        throw new Error('missing bearer token')
      }
      if (path === '/v1/admin/skills/install') {
        return Promise.resolve(jsonResponse({ name: 'safe-skill', digest: 'digest_1', version: '1.0.0' }))
      }
      if (path === '/v1/admin/skills/safe-skill/digest_1/enable?profile=profile_1') {
        return Promise.resolve(jsonResponse({ id: 'assignment-1', installed_skill_id: 'installed-1', profile: 'profile_1', enabled: true }))
      }
      if (path === '/v1/admin/skills/safe-skill/upgrade?profile=profile_1') {
        return Promise.resolve(jsonResponse({ id: 'assignment-2', installed_skill_id: 'installed-2', profile: 'profile_1', enabled: true }))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    useAuthStore.getState().setToken('memory-only-token')
    queryClient.setQueryData(['admin', 'clusters'], [{ id: 'cluster-1', name: 'Payments' }])
    queryClient.setQueryData(['admin', 'models'], [{ id: 'model-1', provider: 'openai', model: 'gpt-5' }])

    renderWithQueryClient(<MutationConsumer />)

    expect(await screen.findByText('default')).toBeInTheDocument()
    expect(queryClient.getQueryCache().find({ queryKey: ['admin', 'clusters'] })?.getObserversCount()).toBe(1)
    expect(queryClient.getQueryCache().find({ queryKey: ['admin', 'models'] })?.getObserversCount()).toBe(1)

    for (const action of ['Install', 'Enable', 'Upgrade']) {
      await user.click(screen.getByRole('button', { name: action }))
      await waitFor(() => expect(screen.getByTestId('mutation-state')).toHaveTextContent('pending'))
      await waitFor(() => expect(refetchResponses).toHaveLength(action === 'Install' ? 1 : action === 'Enable' ? 2 : 3))
      expect(queryClient.getQueryData(['admin', 'clusters'])).toEqual([{ id: 'cluster-1', name: 'Payments' }])
      expect(queryClient.getQueryData(['admin', 'models'])).toEqual([{ id: 'model-1', provider: 'openai', model: 'gpt-5' }])
      act(() => refetchResponses.at(-1)?.(jsonResponse(management)))
      await waitFor(() => expect(screen.getByTestId('mutation-state')).toHaveTextContent('idle'))
      expect(queryClient.getQueryState(['admin', 'clusters'])?.fetchStatus).toBe('idle')
      expect(queryClient.getQueryState(['admin', 'models'])?.fetchStatus).toBe('idle')
    }
  })
})
