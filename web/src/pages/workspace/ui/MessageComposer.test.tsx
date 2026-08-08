import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'

import { MessageComposer } from './MessageComposer'

function renderComposer(overrides: Partial<React.ComponentProps<typeof MessageComposer>> = {}) {
  const props: React.ComponentProps<typeof MessageComposer> = {
    draft: 'Check payments',
    disabled: false,
    sending: false,
    canCancel: false,
    cancelling: false,
    onDraftChange: vi.fn(),
    onSend: vi.fn(),
    onCancel: vi.fn(),
    ...overrides,
  }
  return { props, ...render(<MessageComposer {...props} />) }
}

describe('MessageComposer', () => {
  it('sends a non-empty draft with Enter', async () => {
    const user = userEvent.setup()
    const { props } = renderComposer()

    await user.click(screen.getByRole('textbox', { name: 'Message' }))
    await user.keyboard('{Enter}')

    expect(props.onSend).toHaveBeenCalledOnce()
  })

  it('keeps Shift+Enter for a newline', async () => {
    const user = userEvent.setup()
    const { props } = renderComposer()

    await user.click(screen.getByRole('textbox', { name: 'Message' }))
    await user.keyboard('{Shift>}{Enter}{/Shift}')

    expect(props.onSend).not.toHaveBeenCalled()
  })

  it('does not send while disabled', async () => {
    const user = userEvent.setup()
    const { props } = renderComposer({ disabled: true })

    await user.click(screen.getByRole('textbox', { name: 'Message' }))
    await user.keyboard('{Enter}')

    expect(props.onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('shows cancellation only while a Run can be cancelled', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    const { props, rerender } = renderComposer({ onCancel })
    expect(screen.queryByRole('button', { name: 'Cancel Run' })).not.toBeInTheDocument()

    rerender(<MessageComposer {...props} canCancel />)
    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))

    expect(onCancel).toHaveBeenCalledOnce()
  })
})
