import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'
import { ApprovalGate } from '@/entities/approval/ui/ApprovalGate'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

import { OperationSlip } from './ui/OperationSlip'

describe('workspace rendering security', () => {
  it('renders script-shaped tool output as inert text', async () => {
    const { container } = render(
      <OperationSlip
        toolCall={{
          callId: 'call-1',
          toolName: 'inspect_logs',
          status: 'completed',
          arguments: { query: '<img src=x onerror=alert(1)>' },
          result: '<script>window.pwned=true</script>',
        }}
      />,
    )

    await userEvent.setup().click(screen.getByRole('button'))

    // JSON is escaped before highlighted HTML is inserted; no live nodes.
    expect(screen.getByText('<script>window.pwned=true</script>')).toBeInTheDocument()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it('activates only evidence scheme references', () => {
    render(
      <div>
        <EvidenceLink uri="evidence://run-1/log-1" />
        <EvidenceLink uri="javascript:alert(1)" />
        <EvidenceLink uri="https://example.com/private" />
      </div>,
    )

    expect(screen.getByRole('link', { name: 'evidence://run-1/log-1' })).toHaveAttribute(
      'href',
      'evidence://run-1/log-1',
    )
    expect(screen.getByText('javascript:alert(1)')).not.toHaveAttribute('href')
    expect(screen.getByText('https://example.com/private')).not.toHaveAttribute('href')
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('surfaces an approval mutation failure and leaves the decision retryable', async () => {
    const user = userEvent.setup()
    const decide = vi.fn().mockRejectedValue(new Error('network detail must stay hidden'))
    render(
      <ApprovalGate
        approval={{ id: 'approval-1', summary: 'Restart payments', status: 'pending' }}
        onDecision={decide}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText('Approval decision failed. Try again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    expect(decide).toHaveBeenCalledWith('approval-1', true)
  })
})
