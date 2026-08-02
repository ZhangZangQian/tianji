import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/app/providers'
import { queryClient } from '@/app/query-client'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { WorkspacePage } from './WorkspacePage'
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

  it('moves the context rail into a drawer on compact layouts', async () => {
    const user = userEvent.setup()
    render(<RunContextRail state={{ status: 'queued', evidence: [], approvals: [] }} compact />)

    await user.click(screen.getByRole('button', { name: 'Run details' }))

    expect(await screen.findByRole('dialog', { name: 'Run details' })).toBeInTheDocument()
    expect(screen.getByText('Queued')).toBeInTheDocument()
  })
})
