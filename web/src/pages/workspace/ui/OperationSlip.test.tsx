import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { OperationSlip } from './OperationSlip'

describe('OperationSlip', () => {
  it('does not expose button semantics when a slip has no details', async () => {
    const user = userEvent.setup()
    render(
      <OperationSlip
        toolCall={{ callId: 'call-1', toolName: 'inspect_logs', status: 'proposed' }}
      />,
    )

    const header = screen.getByTestId('operation-slip').firstElementChild
    expect(header).not.toBeNull()
    expect(header).not.toHaveAttribute('tabindex')
    expect(header).not.toHaveAttribute('role')
    expect(header).not.toHaveAttribute('aria-expanded')

    await user.click(header!)

    expect(screen.queryByRole('button')).toBeNull()
  })

  it('reveals escaped, highlighted arguments and result only after toggling', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <OperationSlip
        toolCall={{
          callId: 'call-1',
          toolName: 'inspect_logs',
          status: 'completed',
          arguments: { query: '<img src=x onerror=alert(1)>' },
          result: { '<script>window.pwned=true</script>': 'safe' },
        }}
      />,
    )

    const header = screen.getByRole('button')
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('arguments')).toBeNull()
    expect(screen.queryByText('result')).toBeNull()

    await user.click(header)

    expect(header).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('arguments')).toBeInTheDocument()
    expect(screen.getByText('result')).toBeInTheDocument()
    expect(container.querySelectorAll('.tj-json-key')).toHaveLength(2)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()

    await user.keyboard('{Enter}')

    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('arguments')).toBeNull()
    expect(screen.queryByText('result')).toBeNull()
  })
})
