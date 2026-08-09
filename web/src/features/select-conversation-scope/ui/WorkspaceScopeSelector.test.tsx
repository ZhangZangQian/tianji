import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import type { ConversationScope } from '@/entities/conversation/api/conversations'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { WorkspaceScopeSelector } from './WorkspaceScopeSelector'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json' },
  })
}

const EMPTY_SCOPE: ConversationScope = { environment: null, cluster_ids: [], namespaces: [] }

function ScopeHarness({
  initialScope = EMPTY_SCOPE,
  locked = false,
}: {
  initialScope?: ConversationScope
  locked?: boolean
}) {
  const [scope, setScope] = useState(initialScope)
  return (
    <AppProviders>
      <WorkspaceScopeSelector scope={scope} locked={locked} disabled={false} onChange={setScope} />
      <output aria-label="Scope state">{JSON.stringify(scope)}</output>
    </AppProviders>
  )
}

async function chooseOption(user: ReturnType<typeof userEvent.setup>, label: string) {
  const option = await screen.findByText(label, { selector: '.ant-select-item-option-content' })
  await user.click(option)
}

describe('WorkspaceScopeSelector', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('filters clusters by environment and removes a stale selected cluster', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-token')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          environments: [{ name: 'prod' }, { name: 'staging' }],
          clusters: [
            { external_id: 'cluster-a', name: 'Primary', environment: 'prod' },
            { external_id: 'cluster-b', name: 'Staging', environment: 'staging' },
          ],
          namespaces: ['payments'],
          allow_custom_environment: false,
          allow_custom_namespaces: false,
        }),
      ),
    )
    render(<ScopeHarness />)

    const environment = await screen.findByRole('combobox', { name: 'Environment' })
    await user.click(environment)
    await chooseOption(user, 'prod')

    const clusters = screen.getByRole('combobox', { name: 'Clusters' })
    await user.click(clusters)
    expect(await screen.findByText('Primary', { selector: '.ant-select-item-option-content' })).toBeInTheDocument()
    expect(screen.queryByText('Staging', { selector: '.ant-select-item-option-content' })).not.toBeInTheDocument()
    await chooseOption(user, 'Primary')
    expect(screen.getByLabelText('Scope state')).toHaveTextContent('"cluster_ids":["cluster-a"]')

    await user.click(environment)
    await chooseOption(user, 'staging')

    expect(screen.getByLabelText('Scope state')).toHaveTextContent('"cluster_ids":[]')
  })

  it('renders editable target fields as three peer columns without a nested scope group', async () => {
    useAuthStore.getState().setToken('memory-token')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
      environments: [{ name: 'prod' }],
      clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
      namespaces: ['payments'],
      allow_custom_environment: false,
      allow_custom_namespaces: false,
    })))

    const { container } = render(<ScopeHarness />)

    await screen.findByRole('combobox', { name: 'Environment' })
    expect(container.querySelectorAll(
      '.tj-workspace-context--editable > .tj-workspace-context__field',
    )).toHaveLength(3)
    expect(container.querySelector('.tj-workspace-context__scope')).not.toBeInTheDocument()
    expect(screen.queryByText('Scope')).not.toBeInTheDocument()
  })

  it('selects exact namespace claims without accepting arbitrary tags', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-token')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          environments: [{ name: 'prod' }],
          clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
          namespaces: ['payments'],
          allow_custom_environment: false,
          allow_custom_namespaces: false,
        }),
      ),
    )
    render(<ScopeHarness initialScope={{ environment: 'prod', cluster_ids: [], namespaces: [] }} />)

    const namespaces = await screen.findByRole('combobox', { name: 'Namespaces' })
    await user.click(namespaces)
    await chooseOption(user, 'payments')
    expect(screen.getByLabelText('Scope state')).toHaveTextContent('"namespaces":["payments"]')

    await user.type(namespaces, 'unknown{Enter}')
    expect(screen.getByLabelText('Scope state')).not.toHaveTextContent('unknown')
  })

  it('accepts a custom namespace only when wildcard input is authorized', async () => {
    const user = userEvent.setup()
    useAuthStore.getState().setToken('memory-token')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          environments: [{ name: 'prod' }],
          clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
          namespaces: [],
          allow_custom_environment: true,
          allow_custom_namespaces: true,
        }),
      ),
    )
    render(<ScopeHarness initialScope={{ environment: 'prod', cluster_ids: [], namespaces: [] }} />)

    const namespaces = await screen.findByRole('combobox', { name: 'Namespaces' })
    await waitFor(() => expect(namespaces).toBeEnabled())
    await user.click(namespaces)
    await user.type(namespaces, 'platform,')

    expect(screen.getByLabelText('Scope state')).toHaveTextContent('"namespaces":["platform"]')
  })

  it('explains that cluster-wide reads still require explicit namespaces for mutations', async () => {
    useAuthStore.getState().setToken('memory-token')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
      environments: [{ name: 'prod' }],
      clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
      namespaces: ['payments'],
      allow_custom_environment: false,
      allow_custom_namespaces: false,
    })))
    render(<ScopeHarness initialScope={{ environment: 'prod', cluster_ids: ['cluster-a'], namespaces: [] }} />)

    expect(await screen.findByText(/cluster-wide reads.*mutations require explicit namespace selection/i)).toBeInTheDocument()
  })

  it('renders a read-only cluster-wide summary when the conversation is locked', () => {
    render(
      <ScopeHarness
        locked
        initialScope={{ environment: 'prod', cluster_ids: ['cluster-a'], namespaces: [] }}
      />,
    )

    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.getByText('prod')).toBeInTheDocument()
    expect(screen.getByText('cluster-a')).toBeInTheDocument()
    expect(screen.getByText('Cluster-wide / all authorized namespaces')).toBeInTheDocument()
  })
})
