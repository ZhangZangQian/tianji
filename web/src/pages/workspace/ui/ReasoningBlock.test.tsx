import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import '@/shared/i18n'

import { ReasoningBlock } from './ReasoningBlock'

const reasoning = {
  kind: 'reasoning' as const,
  position: 1,
  id: 'reasoning-1',
  text: 'Inspect cluster health.',
  evidence: [],
}

describe('ReasoningBlock', () => {
  it('closes once when active reasoning becomes complete', () => {
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active />)
    const details = container.querySelector('details')
    expect(details).toHaveAttribute('open')

    rerender(<ReasoningBlock reasoning={reasoning} active={false} />)

    expect(details).not.toHaveAttribute('open')
  })

  it('preserves a manual close while active reasoning text streams', async () => {
    const user = userEvent.setup()
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active />)
    const details = container.querySelector('details')

    await user.click(screen.getByText('Thinking'))
    rerender(<ReasoningBlock reasoning={{ ...reasoning, text: 'Inspect cluster health and logs.' }} active />)

    expect(details).not.toHaveAttribute('open')
  })

  it('preserves a manual reopen after reasoning completed', async () => {
    const user = userEvent.setup()
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active={false} />)
    const details = container.querySelector('details')

    await user.click(screen.getByText('Thinking'))
    rerender(<ReasoningBlock reasoning={{ ...reasoning, evidence: ['evidence:health'] }} active={false} />)

    expect(details).toHaveAttribute('open')
  })
})
