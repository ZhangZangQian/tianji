import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'
import '@/shared/i18n'

import { MessageTimeline } from './MessageTimeline'

function onDecision(): Promise<void> {
  return Promise.resolve()
}

describe('MessageTimeline', () => {
  it('offers localized suggestions that submit their selected prompt from the empty state', async () => {
    const user = userEvent.setup()
    const onSuggestion = vi.fn()
    render(
      <MessageTimeline
        items={[]}
        approvalsDisabled={false}
        onApprovalDecision={onDecision}
        onSuggestion={onSuggestion}
      />,
    )

    expect(screen.getByText('Ask what changed in your cluster.')).not.toBeNull()
    expect(screen.getAllByRole('button')).toHaveLength(3)

    await user.click(screen.getByRole('button', { name: 'What changed in payments?' }))

    expect(onSuggestion).toHaveBeenCalledWith('What changed in payments?')
  })

  it('renders user and agent messages with flat letter avatars and markdown applied', () => {
    render(
      <MessageTimeline
        items={[
          { kind: 'message', position: null, id: 'u1', author: 'user', text: '**status**?' },
          { kind: 'message', position: 3, id: 'a1', author: 'agent', text: 'All **healthy**' },
        ]}
        approvalsDisabled={false}
        onApprovalDecision={onDecision}
      />,
    )
    expect(within(screen.getByRole('article', { name: 'You message' })).getByText('U')).toBeInTheDocument()
    expect(
      within(screen.getByRole('article', { name: 'Agent message' })).getByText('T'),
    ).toBeInTheDocument()
    expect(screen.getByText('status').closest('strong')).not.toBeNull()
    expect(screen.getByText('healthy').closest('strong')).not.toBeNull()
  })

  it('keeps the waiting placeholder for an empty agent message', () => {
    render(
      <MessageTimeline
        items={[{ kind: 'message', position: null, id: 'a1', author: 'agent', text: '' }]}
        approvalsDisabled={false}
        onApprovalDecision={onDecision}
      />,
    )
    expect(screen.getByText('Waiting for Agent…')).not.toBeNull()
  })

  it('orders tool calls and approvals chronologically between messages', () => {
    render(
      <MessageTimeline
        items={sortTimeline([
          { kind: 'message', position: null, id: 'u1', author: 'user', text: '有集群吗' },
          { kind: 'message', position: 5, id: 'a1', author: 'agent', text: '没有' },
          { kind: 'tool-call', position: 2, callId: 'call-1', toolName: 'discover', status: 'completed', result: '{"data":{}}' },
          {
            kind: 'approval',
            position: 4,
            id: 'approval-1',
            summary: 'Restart payments',
            status: 'pending',
          },
        ])}
        approvalsDisabled={false}
        onApprovalDecision={onDecision}
      />,
    )

    const userArticle = screen.getByText('有集群吗').closest('article')
    const toolSlip = screen.getByText('discover').closest('.tj-slip')
    const gate = screen.getAllByText('Restart payments')[0]!.closest('.tj-gate')
    const agentArticle = screen.getByText('没有').closest('article')
    expect(userArticle).not.toBeNull()
    expect(toolSlip).not.toBeNull()
    expect(gate).not.toBeNull()
    expect(agentArticle).not.toBeNull()
    expect(userArticle!.compareDocumentPosition(toolSlip!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(toolSlip!.compareDocumentPosition(gate!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(gate!.compareDocumentPosition(agentArticle!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})
