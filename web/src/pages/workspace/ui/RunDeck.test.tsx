import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import i18n from '@/shared/i18n'

import { RunDeck } from './RunDeck'

const scope = {
  environment: 'production',
  cluster_ids: ['payments'],
  namespaces: ['billing'],
}

describe('RunDeck', () => {
  afterEach(async () => {
    useAuthStore.getState().clearToken()
    await i18n.changeLanguage('en-US')
  })

  it('shows a semantic status badge and the scope chips instead of a run identifier', () => {
    render(<RunDeck status="waiting-approval" scope={scope} onNewSession={vi.fn()} />)

    expect(screen.getByRole('status')).toHaveTextContent('Approval required')
    expect(screen.getByText('env')).toHaveTextContent('env')
    expect(screen.getByText('production')).toBeInTheDocument()
    expect(screen.getByText('payments')).toBeInTheDocument()
    expect(screen.getByText('billing')).toBeInTheDocument()
    expect(screen.queryByText(/^RUN$/)).toBeNull()
  })

  it('renders the phases as an accessible track with done checkmarks only', () => {
    render(<RunDeck status="streaming" scope={scope} onNewSession={vi.fn()} />)

    const track = screen.getByRole('list', { name: 'Phase timeline' })
    expect(within(track).getAllByRole('listitem')).toHaveLength(7)
    expect(track).toHaveTextContent('queued')
    expect(track).toHaveTextContent('execute')
    expect(track.querySelectorAll('svg')).toHaveLength(5)
  })

  it('localizes the phase-track label and run status in Chinese', async () => {
    await i18n.changeLanguage('zh-CN')
    render(<RunDeck status="waiting-approval" scope={scope} onNewSession={vi.fn()} />)

    expect(screen.getByRole('list', { name: '阶段时间线' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('需要审批')
    expect(screen.queryByText(/waiting approval/i)).not.toBeInTheDocument()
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
