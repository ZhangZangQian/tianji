import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import '@/shared/i18n'

import { MessageTimeline } from './MessageTimeline'

function renderTimeline(
  items: Parameters<typeof MessageTimeline>[0]['items'],
  status: WorkspaceStatus = 'idle',
) {
  return render(<MessageTimeline items={items} status={status} />)
}

describe('MessageTimeline', () => {
  it('shows the conversation-first empty state when there are no messages', () => {
    const { container } = renderTimeline([])

    expect(screen.getByText('Start with a specific symptom.')).toBeInTheDocument()
    expect(screen.getByText(/describe the service, time range, or anomalous signal/i)).toBeInTheDocument()
    expect(container.querySelector('[aria-live="polite"]')).toBeInTheDocument()
  })

  it('renders user and agent messages with markdown applied', () => {
    renderTimeline([
      { kind: 'message', position: null, id: 'u1', author: 'user', text: '**status**?', evidence: [] },
      { kind: 'message', position: 3, id: 'a1', author: 'agent', text: 'All **healthy**', evidence: [] },
    ])

    expect(screen.getByText('You')).toBeInTheDocument()
    expect(screen.getByText('Tianji')).toBeInTheDocument()
    expect(screen.getByText('status').closest('strong')).toBeInTheDocument()
    expect(screen.getByText('healthy').closest('strong')).toBeInTheDocument()
  })

  it('preserves turn order when user messages have no server position', () => {
    const { container } = renderTimeline([
      { kind: 'message', position: null, id: 'u1', author: 'user', text: 'A1', evidence: [] },
      { kind: 'message', position: 2, id: 'a1', author: 'agent', text: 'B1', evidence: [] },
      { kind: 'message', position: null, id: 'u2', author: 'user', text: 'A2', evidence: [] },
      { kind: 'message', position: 5, id: 'a2', author: 'agent', text: 'B2', evidence: [] },
    ])

    expect([...container.querySelectorAll('.tj-ev__txt')].map((message) => message.textContent)).toEqual([
      'A1',
      'B1',
      'A2',
      'B2',
    ])
  })

  it('keeps the waiting placeholder for an empty agent message', () => {
    renderTimeline([{ kind: 'message', position: null, id: 'a1', author: 'agent', text: '', evidence: [] }])

    expect(screen.getByText('Waiting for Agent…')).toBeInTheDocument()
  })

  it('renders the Agent label before a tool-first Agent turn', () => {
    renderTimeline([
      {
        kind: 'message',
        position: null,
        id: 'u1',
        author: 'user',
        text: 'Check clusters',
        evidence: [],
      },
      {
        kind: 'tool-call',
        position: 1,
        callId: 'call-1',
        toolName: 'discover',
        status: 'completed',
        arguments: {},
        result: { summary: '0 clusters' },
        evidence: [],
      },
      {
        kind: 'message',
        position: 2,
        id: 'a1',
        author: 'agent',
        text: 'No clusters.',
        evidence: [],
      },
    ])

    const agentLabel = screen.getByText('Tianji')
    const toolName = screen.getByText('discover')
    expect(
      agentLabel.compareDocumentPosition(toolName) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(screen.getAllByText('Tianji')).toHaveLength(1)
  })

  it('renders semantic events in insertion order with item-owned evidence', () => {
    const { container } = renderTimeline([
      { kind: 'message', position: null, id: 'u1', author: 'user', text: 'Check clusters', evidence: [] },
      {
        kind: 'reasoning',
        position: 1,
        id: 'reasoning-1',
        text: 'Inspect health signals.',
        evidence: ['evidence:reasoning'],
      },
      {
        kind: 'message',
        position: 2,
        id: 'a1',
        author: 'agent',
        text: 'I will inspect the clusters.',
        evidence: [],
      },
      {
        kind: 'tool-call',
        position: 3,
        callId: 'call-1',
        toolName: 'discover',
        status: 'completed',
        arguments: { kind: 'cluster' },
        result: { summary: '2 clusters', clusters: ['east', 'west'] },
        evidence: ['evidence:cluster-health'],
      },
      {
        kind: 'reasoning',
        position: 4,
        id: 'reasoning-4',
        text: 'Both results are healthy.',
        evidence: [],
      },
      {
        kind: 'approval',
        position: 5,
        id: 'approval-1',
        summary: 'Restart clusters',
        status: 'pending',
      },
      {
        kind: 'message',
        position: 6,
        id: 'a2',
        author: 'agent',
        text: 'Both clusters are healthy.',
        evidence: ['evidence:answer'],
      },
    ], 'streaming')

    expect(
      [...container.querySelectorAll('[data-timeline-kind]')].map((item) =>
        item.getAttribute('data-timeline-kind'),
      ),
    ).toEqual(['message', 'reasoning', 'message', 'tool-call', 'reasoning', 'message'])
    expect(screen.getAllByText('Thinking')).toHaveLength(2)
    expect(screen.getByText('Inspect health signals.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'evidence:reasoning' }).closest('details')).toHaveClass(
      'tj-reasoning',
    )
    expect(screen.getByText('discover')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByText('2 clusters')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'evidence:cluster-health' })).toBeInTheDocument()
    const answerEvidence = screen.getByRole('link', { name: 'evidence:answer' })
    expect(answerEvidence.closest('article')).toHaveTextContent('Both clusters are healthy.')
    expect(screen.queryByText('Restart clusters')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByText('Evidence')).not.toBeInTheDocument()
  })

  it('moves a suggested investigation into the composer', async () => {
    const user = userEvent.setup()
    const onSuggestion = vi.fn()
    render(<MessageTimeline items={[]} status="idle" onSuggestion={onSuggestion} />)

    await user.click(screen.getByRole('button', { name: 'checkout-api restart' }))

    expect(onSuggestion).toHaveBeenCalledWith('checkout-api restart')
  })

  it('keeps trailing reasoning open while only an empty Agent placeholder follows', () => {
    const { container } = renderTimeline([
      { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
      { kind: 'message', position: null, id: 'agent-after-reasoning-1', author: 'agent', text: '', evidence: [] },
    ], 'streaming')

    expect(container.querySelector('.tj-reasoning')).toHaveAttribute('open')
  })

  it.each([
    {
      name: 'a non-empty Agent message',
      later: { kind: 'message' as const, position: 2, id: 'agent-2', author: 'agent' as const, text: 'Answer.', evidence: [] },
    },
    {
      name: 'a tool call',
      later: { kind: 'tool-call' as const, position: 2, callId: 'call-2', toolName: 'inspect', status: 'completed' as const, evidence: [] },
    },
  ])('closes reasoning when $name follows in the Agent turn', ({ later }) => {
    const { container } = renderTimeline([
      { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
      later,
    ], 'streaming')

    expect(container.querySelector('.tj-reasoning')).not.toHaveAttribute('open')
  })

  it.each(['waiting-approval', 'completed', 'failed', 'cancelled'] satisfies WorkspaceStatus[])(
    'closes trailing reasoning when workspace status becomes %s',
    (status) => {
      const { container } = renderTimeline([
        { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
        { kind: 'message', position: null, id: 'agent-after-reasoning-1', author: 'agent', text: '', evidence: [] },
      ], status)

      expect(container.querySelector('.tj-reasoning')).not.toHaveAttribute('open')
    },
  )
})
