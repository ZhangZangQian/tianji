import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import '@/shared/i18n'

import { RunContextRail } from './RunContextRail'

describe('RunContextRail', () => {
  it('renders the localized run status and pending approval count as statuses', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'waiting-approval',
          evidence: [],
          activities: [],
          timeline: [
            { kind: 'approval', position: 1, id: 'approval-1', summary: 'Restart payments', status: 'pending' },
            { kind: 'approval', position: 2, id: 'approval-2', summary: 'Scale workers', status: 'approved' },
          ],
        }}
      />,
    )

    expect(screen.getByText('Approval required').closest('[role="status"]')).not.toBeNull()
    expect(screen.getByText('1 pending').closest('[role="status"]')).not.toBeNull()
  })

  it('preserves collected activity order and renders activity details', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'streaming',
          evidence: [],
          timeline: [],
          activities: [
            { id: 'activity-1', label: 'phase changed', detail: 'Inspecting payments' },
            { id: 'activity-2', label: 'tool completed', detail: 'Found no errors' },
          ],
        }}
      />,
    )

    const first = screen.getByText('Phase Changed').closest('li')
    const second = screen.getByText('Tool Completed').closest('li')
    expect(first).not.toBeNull()
    expect(second).not.toBeNull()
    expect(first!.compareDocumentPosition(second!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByText('Inspecting payments')).toBeInTheDocument()
    expect(screen.getByText('Found no errors')).toBeInTheDocument()
  })

  it('renders budget and operation metadata as labeled values', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'completed',
          evidence: [],
          activities: [],
          timeline: [],
          budget: { model_turns: 2, elapsed_seconds: 1.5 },
          operation: {
            id: 'operation-1',
            tool_name: 'inspect_payments',
            status: 'completed',
            outcome: 'No incidents found',
          },
        }}
      />,
    )

    expect(screen.getByText('2 model turns').closest('dt')).not.toBeNull()
    expect(screen.getByText('1.5s elapsed').closest('dt')).not.toBeNull()
    expect(screen.getByText('2').closest('dd')).not.toBeNull()
    expect(screen.getByText('1.5s').closest('dd')).not.toBeNull()
    expect(screen.getByText('Tool').closest('dt')).not.toBeNull()
    expect(screen.getByText('inspect_payments').closest('dd')).not.toBeNull()
    expect(screen.getByText('No incidents found').closest('dd')).not.toBeNull()
  })

  it('labels missing or non-finite budget readings as not reported', () => {
    render(
      <RunContextRail
        compact={false}
        state={{
          status: 'queued',
          evidence: [],
          activities: [],
          timeline: [],
          budget: { model_turns: Number.NaN, elapsed_seconds: Number.POSITIVE_INFINITY },
        }}
      />,
    )

    expect(screen.getAllByText('Not reported')).toHaveLength(2)
    expect(screen.getAllByText('—')).toHaveLength(5)
    expect(screen.queryByText('0 model turns')).toBeNull()
    expect(screen.queryByText('0s elapsed')).toBeNull()
  })
})
