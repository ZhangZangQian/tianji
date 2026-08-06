import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'

import { MessageComposer } from './MessageComposer'

function renderComposer({
  draft = 'Investigate the payment failures',
  disabled = false,
  sending = false,
  canCancel = false,
  cancelling = false,
  onDraftChange = vi.fn(),
  onSend = vi.fn(),
  onCancel = vi.fn(),
}: Partial<React.ComponentProps<typeof MessageComposer>> = {}) {
  render(
    <MessageComposer
      draft={draft}
      disabled={disabled}
      sending={sending}
      canCancel={canCancel}
      cancelling={cancelling}
      onDraftChange={onDraftChange}
      onSend={onSend}
      onCancel={onCancel}
    />,
  )

  return { onDraftChange, onSend, onCancel }
}

describe('MessageComposer', () => {
  it('keeps its text value controlled and reports edits to its parent', async () => {
    const user = userEvent.setup()
    const { onDraftChange } = renderComposer({ draft: 'Initial draft' })

    const input = screen.getByRole('textbox', { name: 'Message' })
    expect(input).toHaveValue('Initial draft')

    await user.type(input, '!')

    expect(onDraftChange).toHaveBeenCalledWith('Initial draft!')
    expect(input).toHaveValue('Initial draft')
  })

  it('submits a non-empty draft from the send button and plain Enter', async () => {
    const user = userEvent.setup()
    const { onSend } = renderComposer()

    await user.click(screen.getByRole('button', { name: 'Send' }))
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), { key: 'Enter' })

    expect(onSend).toHaveBeenCalledTimes(2)
  })

  it('keeps Shift+Enter and both IME composition Enter signals available for new lines', () => {
    const { onSend } = renderComposer()
    const input = screen.getByRole('textbox', { name: 'Message' })

    const shiftedEnter = fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    const composingEnter = new KeyboardEvent('keydown', {
      bubbles: true,
      cancelable: true,
      key: 'Enter',
    })
    Object.defineProperty(composingEnter, 'isComposing', { value: true })
    input.dispatchEvent(composingEnter)
    const legacyImeEnter = fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 })

    expect(shiftedEnter).toBe(true)
    expect(composingEnter.defaultPrevented).toBe(false)
    expect(legacyImeEnter).toBe(true)
    expect(onSend).not.toHaveBeenCalled()
  })

  it('does not submit whitespace-only or disabled drafts', () => {
    const empty = renderComposer({ draft: '  ' })
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), { key: 'Enter' })
    expect(empty.onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()

    const disabled = renderComposer({ draft: 'Deploy the fix', disabled: true })
    fireEvent.keyDown(screen.getAllByRole('textbox', { name: 'Message' })[1]!, { key: 'Enter' })
    expect(disabled.onSend).not.toHaveBeenCalled()
  })

  it('renders translated hints and honors cancel loading state', async () => {
    const user = userEvent.setup()
    const { onCancel } = renderComposer({ canCancel: true })

    expect(screen.getByText('read-only tools run automatically · mutation routes to approval · fail closed')).toBeInTheDocument()
    expect(screen.getByText('↵ send')).toBeInTheDocument()
    expect(screen.getByText('⇧↵ newline')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Cancel Run' }))
    expect(onCancel).toHaveBeenCalledOnce()
  })

  it('disables cancellation while it is pending', () => {
    renderComposer({ canCancel: true, cancelling: true })

    expect(screen.getByRole('button', { name: /cancel run/i })).toBeDisabled()
  })
})
