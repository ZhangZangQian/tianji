import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { WorkspaceMessage } from '@/entities/agent-event/model/types'

import { MessageTimeline } from './MessageTimeline'

function message(overrides: Partial<WorkspaceMessage> = {}): WorkspaceMessage {
  return { id: 'm1', author: 'agent', text: 'hello', ...overrides }
}

describe('MessageTimeline', () => {
  it('shows the empty state when there are no messages', () => {
    render(<MessageTimeline messages={[]} />)
    expect(screen.getByText('Ask an operational question to begin.')).not.toBeNull()
  })

  it('renders user and agent messages with markdown applied', () => {
    render(
      <MessageTimeline
        messages={[
          message({ id: 'u1', author: 'user', text: '**status**?' }),
          message({ id: 'a1', author: 'agent', text: 'All **healthy**' }),
        ]}
      />,
    )
    expect(screen.getByText('You')).not.toBeNull()
    expect(screen.getByText('Agent')).not.toBeNull()
    expect(screen.getByText('status').closest('strong')).not.toBeNull()
    expect(screen.getByText('healthy').closest('strong')).not.toBeNull()
  })

  it('keeps the waiting placeholder for an empty agent message', () => {
    render(<MessageTimeline messages={[message({ id: 'a1', author: 'agent', text: '' })]} />)
    expect(screen.getByText('Waiting for Agent…')).not.toBeNull()
  })
})
