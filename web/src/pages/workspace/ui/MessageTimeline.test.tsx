import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'

import { MessageTimeline } from './MessageTimeline'

function onDecision(): Promise<void> {
  return Promise.resolve()
}

describe('MessageTimeline', () => {
  it('shows the empty state when there are no items', () => {
    render(<MessageTimeline items={[]} approvalsDisabled={false} onApprovalDecision={onDecision} />)
    expect(screen.getByText('Ask an operational question to begin.')).not.toBeNull()
  })

  it('renders user and agent messages with markdown applied', () => {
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
    expect(screen.getByText('You')).not.toBeNull()
    expect(screen.getByText('Agent')).not.toBeNull()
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
    const toolCard = screen.getByText('discover').closest('.ant-card')
    const approvalCard = screen.getByText('Restart payments').closest('.ant-card')
    const agentArticle = screen.getByText('没有').closest('article')
    expect(userArticle).not.toBeNull()
    expect(toolCard).not.toBeNull()
    expect(approvalCard).not.toBeNull()
    expect(agentArticle).not.toBeNull()
    expect(userArticle!.compareDocumentPosition(toolCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(toolCard!.compareDocumentPosition(approvalCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(approvalCard!.compareDocumentPosition(agentArticle!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})
