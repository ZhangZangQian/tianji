import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import '@/shared/i18n'

import { RunDeck } from './RunDeck'

const scope = {
  environment: 'production',
  cluster_ids: ['payments'],
  namespaces: ['billing'],
}

describe('RunDeck', () => {
  afterEach(() => {
    useAuthStore.getState().clearToken()
  })

  it('shows a semantic status badge and the scope chips instead of a run identifier', () => {
    render(<RunDeck status="waiting-approval" scope={scope} onNewSession={vi.fn()} />)

    expect(screen.getByRole('status')).toHaveTextContent('Waiting Approval')
    expect(screen.getByText('env')).toHaveTextContent('env')
    expect(screen.getByText('production')).toBeInTheDocument()
    expect(screen.getByText('payments')).toBeInTheDocument()
    expect(screen.getByText('billing')).toBeInTheDocument()
    expect(screen.queryByText(/^RUN$/)).toBeNull()
  })

  it('renders the phases as an accessible track with done checkmarks only', () => {
    render(<RunDeck status="streaming" scope={scope} onNewSession={vi.fn()} />)

    const track = screen.getByRole('list', { name: 'Run phases' })
    expect(track).toHaveTextContent('queued')
    expect(track).toHaveTextContent('execute')
    expect(track.querySelectorAll('svg')).toHaveLength(5)
  })

  it('enables the new-session action for an authenticated user', async () => {
    const user = userEvent.setup()
    const onNewSession = vi.fn()
    useAuthStore.getState().setToken('session-token')
    render(<RunDeck status="idle" scope={scope} onNewSession={onNewSession} />)

    await user.click(screen.getByRole('button', { name: 'New session' }))

    expect(onNewSession).toHaveBeenCalledOnce()
  })
})
