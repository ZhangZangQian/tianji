import { render, screen } from '@testing-library/react'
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
    expect(screen.getByText('Scope')).toBeInTheDocument()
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
      if (path === '/v1/conversations') {
        return Promise.resolve(
          jsonResponse(
            {
              id: 'conversation-1',
              status: 'active',
              scope: { environment: 'production', cluster_ids: ['east-1'], namespaces: ['payments'] },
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
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Payments are healthy.')).toBeInTheDocument()
    expect(screen.getByText('Check payments')).toBeInTheDocument()
    expect(screen.getByText('production')).toBeInTheDocument()
    expect(screen.getByText('east-1 / payments')).toBeInTheDocument()
    const evidence = screen.getByRole('link', { name: 'evidence:run-1' })
    expect(evidence.closest('article')).toHaveTextContent('Payments are healthy.')
    expect(screen.queryByText('Completed')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('')

    await user.click(screen.getByRole('button', { name: 'New session' }))
    expect(screen.queryByText('Check payments')).not.toBeInTheDocument()
    expect(screen.getByText('Start with a specific symptom.')).toBeInTheDocument()
  })

  it('keeps the draft after message submission fails', async () => {
    const user = userEvent.setup()
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ id: 'conversation-1', status: 'active' }, 201))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Service unavailable' }, 503))
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace('secret-token')

    await user.type(screen.getByLabelText(/message/i), 'Keep this draft')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Service unavailable')).toBeInTheDocument()
    expect(screen.getByLabelText(/message/i)).toHaveValue('Keep this draft')
  })

  it('aborts the active stream before a hung cancellation request resolves', async () => {
    const user = userEvent.setup()
    let resolveCancel: ((response: Response) => void) | undefined
    const streamSignals: AbortSignal[] = []
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({ id: 'conversation-1', status: 'active' }, 201))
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
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))

    expect(streamSignals[0]?.aborted).toBe(true)
    expect(screen.queryByRole('button', { name: /cancel run/i })).not.toBeInTheDocument()
    resolveCancel?.(jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'cancelled' }))
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/v1/runs/run-1/cancel', expect.anything()))
    await vi.waitFor(() => expect(screen.queryByText('Waiting for Agent…')).not.toBeInTheDocument())
  })

  it('restores a failed cancellation Run, reconnects it, and allows retry', async () => {
    const user = userEvent.setup()
    const streamSignals: AbortSignal[] = []
    let cancellationAttempts = 0
    const fetchMock = vi.fn().mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({ id: 'conversation-1', status: 'active' }, 201))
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
      if (path === '/v1/conversations') {
        return Promise.resolve(jsonResponse({ id: 'conversation-1', status: 'active' }, 201))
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
