import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'

import { ApprovalGate } from './ApprovalGate'

type ApprovalStatus = 'pending' | 'approved' | 'rejected'
type DecisionHandler = (id: string, approved: boolean) => Promise<void>

function renderGate({
  status = 'pending',
  summary = 'Restart the payments worker --force',
  onDecision = vi.fn<DecisionHandler>().mockResolvedValue(undefined),
}: {
  status?: ApprovalStatus
  summary?: string
  onDecision?: DecisionHandler
} = {}) {
  render(
    <ApprovalGate
      approval={{ id: 'approval-1', summary, status }}
      onDecision={onDecision}
    />,
  )

  return onDecision
}

describe('ApprovalGate', () => {
  it('renders a pending gate with only its base visual class', () => {
    renderGate()

    expect(screen.getByTestId('approval-gate').classList).toHaveLength(1)
  })

  it('submits an approval once and replaces actions with the approved decision', async () => {
    const user = userEvent.setup()
    let resolveDecision: (() => void) | undefined
    const onDecision = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveDecision = resolve
        }),
    )
    renderGate({ onDecision })

    const approveButton = screen.getByRole('button', { name: 'Approve' })
    const rejectButton = screen.getByRole('button', { name: 'Reject' })

    await user.click(approveButton)

    expect(onDecision).toHaveBeenCalledWith('approval-1', true)
    expect(approveButton).toBeDisabled()
    expect(rejectButton).toBeDisabled()

    resolveDecision?.()

    expect(await screen.findByText('Approved. The mutation is executing; evidence will be appended.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Approved — executing')
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })

  it('replaces actions with the rejected decision after a successful rejection', async () => {
    const user = userEvent.setup()
    const onDecision = renderGate()

    await user.click(screen.getByRole('button', { name: 'Reject' }))

    await waitFor(() => expect(onDecision).toHaveBeenCalledWith('approval-1', false))
    expect(await screen.findByText('Rejected. The run is halted and no mutation was applied.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Rejected — run halted')
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })

  it('shows a retryable, translated failure without revealing the thrown error', async () => {
    const user = userEvent.setup()
    const onDecision = vi.fn().mockRejectedValue(new Error('private backend detail'))
    renderGate({ onDecision })

    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText('Approval decision failed. Try again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    expect(screen.queryByText('private backend detail')).toBeNull()
  })

  it('renders an already-decided approval without decision controls', () => {
    renderGate({ status: 'approved' })

    expect(screen.getByRole('status')).toHaveTextContent('Approved — executing')
    expect(screen.getByText('Approved. The mutation is executing; evidence will be appended.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })

  it('escapes command preview input while keeping only the approved highlight classes', () => {
    const summary = '<img src=x onerror=alert(1)> deploy --force # operator note'
    const { container } = render(
      <ApprovalGate
        approval={{ id: 'approval-1', summary, status: 'pending' }}
        onDecision={vi.fn().mockResolvedValue(undefined)}
      />,
    )

    expect(screen.getByText(summary)).toBeInTheDocument()
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelectorAll('.tj-json-flag')).toHaveLength(1)
    expect(container.querySelectorAll('.tj-json-comment')).toHaveLength(2)
    const syntaxClassPrefix = ['tj', ''].join('-')
    const syntaxClasses = Array.from(container.querySelectorAll('[class]'))
      .flatMap((element) => Array.from(element.classList))
      .filter((className) => className.startsWith(syntaxClassPrefix))

    expect(new Set(syntaxClasses)).toEqual(new Set(['tj-json-flag', 'tj-json-comment']))
  })
})
