import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { WorkspacePage } from './WorkspacePage'
import { ConnectionBanner } from './ui/ConnectionBanner'
import { RunContextRail } from './ui/RunContextRail'

function jsonResponse(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function streamResponse(body: string): Response {
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

function renderWorkspace() {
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

  it('shows an empty unauthenticated workspace and keeps send disabled', () => {
    renderWorkspace()

    expect(screen.getByRole('heading', { name: 'Agent workspace' })).toBeInTheDocument()
    expect(screen.getByLabelText(/short-lived bearer token/i)).toHaveAttribute(
      'autocomplete',
      'off',
    )
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.getByText('No active Run')).toBeInTheDocument()
  })

  it('exposes the workspace as a named region with a shared page header', () => {
    renderWorkspace()

    expect(screen.getByRole('region', { name: 'Agent workspace' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Agent workspace' }).closest('header')).toBeInTheDocument()
  })

  it('uses one live wide-layout query for both column stacking and the compact context rail', () => {
    const wideQuery = '(min-width: 1280px)'
    const listeners = new Set<(event: MediaQueryListEvent) => void>()
    const addEventListener = vi.fn(
      (type: string, listener: (event: MediaQueryListEvent) => void) => {
        if (type === 'change') listeners.add(listener)
      },
    )
    const removeEventListener = vi.fn(
      (type: string, listener: (event: MediaQueryListEvent) => void) => {
        if (type === 'change') listeners.delete(listener)
      },
    )
    const wideMedia = {
      matches: true,
      media: wideQuery,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener,
      removeEventListener,
      dispatchEvent: vi.fn(),
    }
    const matchMedia = vi.fn().mockImplementation((query: string) =>
      query === wideQuery
        ? wideMedia
        : {
            ...wideMedia,
            matches: true,
            media: query,
            addEventListener: vi.fn(),
            removeEventListener: vi.fn(),
          },
    )
    vi.stubGlobal('matchMedia', matchMedia)

    const { container, unmount } = renderWorkspace()
    const layout = container.querySelector('[class*="workspace__layout"]')

    expect(matchMedia).toHaveBeenCalledWith(wideQuery)
    expect(layout?.classList).toHaveLength(1)
    expect(screen.getByRole('complementary', { name: 'Run details' })).toBeInTheDocument()

    act(() => {
      for (const listener of listeners) {
        listener({ matches: false, media: wideQuery } as MediaQueryListEvent)
      }
    })

    expect(layout?.classList).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Run details' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Run details' })).not.toBeInTheDocument()

    const subscribedListener = addEventListener.mock.calls[0]?.[1]
    unmount()
    expect(removeEventListener).toHaveBeenCalledWith('change', subscribedListener)
    expect(listeners).toHaveLength(0)
  })

  it('creates a conversation, streams a Run, and reaches completed state', async () => {
    const user = userEvent.setup()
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
        expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer secret-token')
        return Promise.resolve(
          streamResponse(
            [
              'id: 1\nevent: run_started\ndata: {"type":"run_started","run_id":"run-1"}\n\n',
              'id: 2\nevent: message_delta\ndata: {"type":"message_delta","text":"Payments are healthy."}\n\n',
              'id: 3\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n',
            ].join(''),
          ),
        )
      }
      throw new Error(`Unexpected request: ${path}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace()

    await user.type(screen.getByLabelText(/short-lived bearer token/i), 'secret-token')
    await user.type(screen.getByLabelText(/message/i), 'Check payments')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('Payments are healthy.')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('')
  })

  it('keeps the draft after message submission fails', async () => {
    const user = userEvent.setup()
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ id: 'conversation-1', status: 'active' }, 201))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Service unavailable' }, 503))
    vi.stubGlobal('fetch', fetchMock)
    renderWorkspace()

    await user.type(screen.getByLabelText(/short-lived bearer token/i), 'secret-token')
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
    renderWorkspace()

    await user.type(screen.getByLabelText(/short-lived bearer token/i), 'secret-token')
    await user.type(screen.getByLabelText(/message/i), 'Cancel this run')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))

    expect(streamSignals[0]?.aborted).toBe(true)
    expect(screen.getByRole('button', { name: /cancel run/i })).toBeDisabled()
    expect(screen.getByText('Cancellation requested')).toBeInTheDocument()
    expect(screen.queryByText('Cancelled')).not.toBeInTheDocument()
    resolveCancel?.(jsonResponse({ id: 'run-1', conversation_id: 'conversation-1', status: 'cancelled' }))
    await vi.waitFor(() => expect(screen.getByText('Cancelled')).toBeInTheDocument())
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
    renderWorkspace()

    await user.type(screen.getByLabelText(/short-lived bearer token/i), 'secret-token')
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
    expect(await screen.findByText('Cancelled')).toBeInTheDocument()
    expect(cancellationAttempts).toBe(2)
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
    const rendered = renderWorkspace()

    await user.type(screen.getByLabelText(/short-lived bearer token/i), 'secret-token')
    await user.type(screen.getByLabelText(/message/i), 'Unmount this run')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(streamSignals).toHaveLength(1))

    rendered.unmount()
    expect(streamSignals[0]?.aborted).toBe(true)
  })

  it('moves the context rail into a token-sized drawer on compact layouts', async () => {
    const user = userEvent.setup()
    render(<RunContextRail state={{ status: 'queued', timeline: [], evidence: [], activities: [] }} compact />)

    await user.click(screen.getByRole('button', { name: 'Run details' }))

    const dialog = await screen.findByRole('dialog', { name: 'Run details' })
    expect(dialog.closest('.ant-drawer-content-wrapper')).toHaveStyle({ width: '360px' })
    expect(screen.getByText('Queued')).toBeInTheDocument()
  })

  it('presents Run phases, collected activity, and budget context on desktop', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'streaming',
          evidence: [],
          timeline: [],
          activities: [{ id: 'event-1', label: 'phase changed', detail: 'Investigating payments' }],
          budget: { model_turns: 2, elapsed_seconds: 1.5 },
        }}
      />,
    )

    expect(screen.getByText('Phase timeline')).toBeInTheDocument()
    expect(screen.getByText('Phase Changed')).toBeInTheDocument()
    expect(screen.getByText('Investigating payments')).toBeInTheDocument()
    expect(screen.getByText('Budget and elapsed')).toBeInTheDocument()
    expect(screen.getByText('2 model turns')).toBeInTheDocument()
    expect(screen.getByText('1.5s elapsed')).toBeInTheDocument()
  })

  it('renders a singular model turn label', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'streaming',
          evidence: [],
          timeline: [],
          activities: [],
          budget: { model_turns: 1 },
        }}
      />,
    )

    expect(screen.getByText('1 model turn')).toBeInTheDocument()
  })

  it('presents terminal, authorization, and offline stream states', () => {
    const rendered = render(<ConnectionBanner status="completed" error={null} connection="terminal" />)
    expect(screen.getByText('Run stream ended.')).toBeInTheDocument()

    rendered.rerender(<ConnectionBanner status="failed" error={null} connection="auth-error" />)
    expect(screen.getByText('Stream access was denied.')).toBeInTheDocument()

    rendered.rerender(<ConnectionBanner status="reconnecting" error={null} connection="offline" />)
    expect(screen.getByText('You are offline. Reconnecting when available.')).toBeInTheDocument()
  })
})
