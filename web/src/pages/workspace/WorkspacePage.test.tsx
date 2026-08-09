import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { WorkspacePage } from './WorkspacePage'
import { ConnectionBanner } from './ui/ConnectionBanner'

function jsonResponse(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function streamResponse(body: string): Response {
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

const WORKSPACE_TARGETS = {
  environments: [{ name: 'prod' }],
  clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
  namespaces: ['payments'],
  allow_custom_environment: false,
  allow_custom_namespaces: false,
}

async function chooseOption(user: ReturnType<typeof userEvent.setup>, label: string) {
  const option = await screen.findByText(label, { selector: '.ant-select-item-option-content' })
  await user.click(option)
}

async function selectRequiredScope(user: ReturnType<typeof userEvent.setup>) {
  const environment = await screen.findByRole('combobox', { name: 'Environment' })
  await user.click(environment)
  await chooseOption(user, 'prod')
  const clusters = screen.getByRole('combobox', { name: 'Clusters' })
  await user.click(clusters)
  await chooseOption(user, 'Primary')
  const namespaces = screen.getByRole('combobox', { name: 'Namespaces' })
  await user.click(namespaces)
  await chooseOption(user, 'payments')
}

function renderWorkspace(token?: string) {
  if (token) useAuthStore.getState().setToken(token)
  return render(
    <AppProviders>
      <WorkspacePage />
    </AppProviders>,
  )
}

describe('WorkspacePage', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('shows the simplified unauthenticated workspace and keeps send disabled', () => {
    renderWorkspace()

    expect(screen.queryByText('Agentic workspace')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'How can Tianji help?' })).toBeInTheDocument()
    expect(screen.getByText('Environment')).toBeInTheDocument()
    expect(screen.getByText('Clusters')).toBeInTheDocument()
    expect(screen.getByText('Namespaces')).toBeInTheDocument()
    expect(screen.queryByText('Scope')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'checkout-api restart' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.queryByLabelText(/short-lived bearer token/i)).not.toBeInTheDocument()

    for (const removed of [
      'Run status',
      'Budget and elapsed',
      'Phase timeline',
      'Approvals',
      'Run details',
      'No active Run',
    ]) {
      expect(screen.queryByText(removed)).not.toBeInTheDocument()
    }
  })

  it('creates a conversation, streams messages, updates context, and starts a new session', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        expect(JSON.parse(String(init?.body))).toEqual({
          scope: {
            environment: 'prod',
            cluster_ids: ['cluster-a'],
            namespaces: ['payments'],
          },
        })
        return Promise.resolve(
          jsonResponse(
            {
              id: 'conversation-1',
              status: 'active',
              scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
            },
            201,
          ),
        )
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(
          jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'queued' }, 202),
        )
      }
      if (path === '/v1/runs/run-1/events') {
        expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer secret-token')
        return Promise.resolve(
          streamResponse(
            [
              'id: 1\nevent: run_started\ndata: {"type":"run_started","run_id":"run-1"}\n\n',
              'id: 2\nevent: message_delta\ndata: {"type":"message_delta","text":"Payments are healthy.","evidence_refs":["evidence:run-1"]}\n\n',
              'id: 3\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n',
            ].join(''),
          ),
        )
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Check payments')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    await selectRequiredScope(user)
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Payments are healthy.')).toBeInTheDocument()
    expect(screen.getByText('Check payments')).toBeInTheDocument()
    expect(screen.getByText('prod')).toBeInTheDocument()
    expect(screen.getByText(/cluster-a/)).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Environment' })).not.toBeInTheDocument()
    const evidence = screen.getByRole('link', { name: 'evidence:run-1' })
    expect(evidence.closest('article')).toHaveTextContent('Payments are healthy.')
    expect(screen.queryByText('Completed')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('')

    await user.click(screen.getByRole('button', { name: 'New session' }))
    expect(screen.queryByText('Check payments')).not.toBeInTheDocument()
    expect(screen.getByText('Start with a specific symptom.')).toBeInTheDocument()
    expect(await screen.findByRole('combobox', { name: 'Environment' })).toHaveValue('')
  })

  it('keeps the draft after message submission fails', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(
          jsonResponse({
            id: 'conversation-1',
            status: 'active',
            scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
          }, 201),
        )
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(jsonResponse({ detail: 'Service unavailable' }, 503))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Keep this draft')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Service unavailable')).toBeInTheDocument()
    expect(screen.getByLabelText(/message/i)).toHaveValue('Keep this draft')
  })

  it('keeps the selected scope editable after conversation creation fails', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({ detail: 'Target catalog changed' }, 409))
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Keep target')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Target catalog changed')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Environment' })).toBeInTheDocument()
    expect(document.querySelector('.ant-select-content[title="prod"]')).toBeInTheDocument()
    expect(screen.getByLabelText(/message/i)).toHaveValue('Keep target')
  })

  it('can clear a selected scope before the first message', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse(WORKSPACE_TARGETS)),
    )
    renderWorkspace('secret-token')

    await selectRequiredScope(user)
    const newSession = screen.getByRole('button', { name: 'New session' })
    expect(newSession).toBeEnabled()

    await user.click(newSession)

    expect(await screen.findByRole('combobox', { name: 'Environment' })).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('clears stale scope and blocks send while a replacement actor catalog loads', async () => {
    const user = userEvent.setup()
    let resolveReplacementCatalog: ((response: Response) => void) | undefined
    const fetchMock = vi.fn().mockImplementation((_path: string, init?: RequestInit) => {
      const authorization = new Headers(init?.headers).get('Authorization')
      if (authorization === 'Bearer actor-a') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (authorization === 'Bearer actor-b') {
        return new Promise<Response>((resolve) => {
          resolveReplacementCatalog = resolve
        })
      }
      throw new Error(`Unexpected authorization: ${authorization}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('actor-a')

    await user.type(screen.getByLabelText(/message/i), 'Check payments')
    await selectRequiredScope(user)
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()

    act(() => useAuthStore.getState().setToken('actor-b'))

    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Environment' })).toHaveValue(''))
    expect(screen.getByRole('combobox', { name: 'Environment' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()

    resolveReplacementCatalog?.(jsonResponse({
      environments: [{ name: 'staging' }],
      clusters: [{ external_id: 'cluster-b', name: 'Staging', environment: 'staging' }],
      namespaces: ['platform'],
      allow_custom_environment: false,
      allow_custom_namespaces: false,
    }))
  })

  it('ignores a conversation creation result after starting a new session', async () => {
    const user = userEvent.setup()
    let resolveCreate: ((response: Response) => void) | undefined
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return new Promise<Response>((resolve) => {
          resolveCreate = resolve
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Old request')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await user.click(screen.getByRole('button', { name: 'New session' }))

    resolveCreate?.(jsonResponse({
      id: 'conversation-old',
      status: 'active',
      scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
    }, 201))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/v1/conversations', expect.anything()))
    expect(screen.queryByText('Old request')).not.toBeInTheDocument()
    expect(await screen.findByRole('combobox', { name: 'Environment' })).toHaveValue('')
    expect(screen.queryByText('conversation-old')).not.toBeInTheDocument()
  })

  it('does not create duplicate conversations when Enter is pressed twice', async () => {
    const user = userEvent.setup()
    let resolveCreate: ((response: Response) => void) | undefined
    const fetchMock = vi.fn().mockImplementation((path: string) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return new Promise<Response>((resolve) => {
          resolveCreate = resolve
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    const message = screen.getByLabelText(/message/i)
    await user.type(message, 'Only once')
    await selectRequiredScope(user)
    await user.click(message)
    await user.keyboard('{Enter}{Enter}')

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([path]) => path === '/v1/conversations')).toHaveLength(1)
    })
    resolveCreate?.(jsonResponse({ detail: 'Stop test request' }, 503))
    expect(await screen.findByText('Stop test request')).toBeInTheDocument()
  })

  it('aborts the active stream before a hung cancellation request resolves', async () => {
    const user = userEvent.setup()
    let resolveCancel: ((response: Response) => void) | undefined
    const streamSignals: AbortSignal[] = []
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({
          id: 'conversation-1',
          status: 'active',
          scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
        }, 201))
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(
          jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'queued' }, 202),
        )
      }
      if (path === '/v1/runs/run-1/events') {
        const signal = init?.signal as AbortSignal
        streamSignals.push(signal)
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        })
      }
      if (path === '/v1/runs/run-1/cancel') {
        return new Promise<Response>((resolve) => {
          resolveCancel = resolve
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Cancel this run')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))

    expect(streamSignals[0]?.aborted).toBe(true)
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
    resolveCancel?.(jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'cancelled' }))
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/v1/runs/run-1/cancel', expect.anything()))
    await vi.waitFor(() => expect(screen.queryByText('Waiting for Agent…')).not.toBeInTheDocument())
  })

  it.each([
    { label: 'successful', response: jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'cancelled' }) },
    { label: 'failed', response: jsonResponse({ detail: 'Old cancellation failed' }, 503) },
  ])('keeps a reset session clean after a $label cancellation settles', async ({ response }) => {
    const user = userEvent.setup()
    let resolveCancel: ((response: Response) => void) | undefined
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({
          id: 'conversation-1',
          status: 'active',
          scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
        }, 201))
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(
          jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'queued' }, 202),
        )
      }
      if (path === '/v1/runs/run-1/events') {
        const signal = init?.signal as AbortSignal
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        })
      }
      if (path === '/v1/runs/run-1/cancel') {
        return new Promise<Response>((resolve) => {
          resolveCancel = resolve
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Reset cancellation')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByRole('button', { name: 'Cancel Run' })
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))
    await user.click(screen.getByRole('button', { name: 'New session' }))

    const environment = await screen.findByRole('combobox', { name: 'Environment' })
    expect(environment).toBeEnabled()
    expect(environment).toHaveValue('')

    resolveCancel?.(response)
    await waitFor(() => expect(queryClient.isMutating()).toBe(0))

    expect(screen.getByRole('combobox', { name: 'Environment' })).toBeEnabled()
    expect(screen.queryByText('Old cancellation failed')).not.toBeInTheDocument()
    expect(screen.queryByText('Reset cancellation')).not.toBeInTheDocument()
  })

  it('restores a failed cancellation Run, reconnects it, and allows retry', async () => {
    const user = userEvent.setup()
    const streamSignals: AbortSignal[] = []
    let cancellationAttempts = 0
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({
          id: 'conversation-1',
          status: 'active',
          scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
        }, 201))
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(
          jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'queued' }, 202),
        )
      }
      if (path === '/v1/runs/run-1/events') {
        const signal = init?.signal as AbortSignal
        streamSignals.push(signal)
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        })
      }
      if (path === '/v1/runs/run-1/cancel') {
        cancellationAttempts += 1
        return Promise.resolve(
          cancellationAttempts === 1
            ? jsonResponse({ detail: 'Cancellation unavailable' }, 503)
            : jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'cancelled' }),
        )
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Retry cancellation')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))

    expect(streamSignals[0]?.aborted).toBe(true)
    expect(await screen.findByText('Cancellation unavailable')).toBeInTheDocument()
    await vi.waitFor(() => expect(streamSignals).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Cancel Run' })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))
    expect(streamSignals[1]?.aborted).toBe(true)
    await vi.waitFor(() => expect(cancellationAttempts).toBe(2))
    expect(screen.queryByRole('button', { name: 'Cancel Run' })).not.toBeInTheDocument()
  })

  it('aborts the active stream when the workspace unmounts', async () => {
    const user = userEvent.setup()
    const streamSignals: AbortSignal[] = []
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/workspace/targets') return Promise.resolve(jsonResponse(WORKSPACE_TARGETS))
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({
          id: 'conversation-1',
          status: 'active',
          scope: { environment: 'prod', cluster_ids: ['cluster-a'], namespaces: ['payments'] },
        }, 201))
      }
      if (path === '/v1/conversations/conversation-1/messages') {
        return Promise.resolve(
          jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'queued' }, 202),
        )
      }
      if (path === '/v1/runs/run-1/events') {
        const signal = init?.signal as AbortSignal
        streamSignals.push(signal)
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        })
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const rendered = renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Unmount this run')
    await selectRequiredScope(user)
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))

    rendered.unmount()
    expect(streamSignals[0]?.aborted).toBe(true)
  })

  it('hides terminal state while keeping attention-required connection states accessible', () => {
    const rendered = render(<ConnectionBanner status="completed" error={null} connection="terminal" />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('Run stream ended.')).not.toBeInTheDocument()

    rendered.rerender(<ConnectionBanner status="failed" error={null} connection="auth-error" />)
    expect(screen.getByText('Stream access was denied.')).toBeInTheDocument()

    rendered.rerender(<ConnectionBanner status="reconnecting" error={null} connection="offline" />)
    expect(screen.getByText('You are offline. Reconnecting when available.')).toBeInTheDocument()
  })
})
