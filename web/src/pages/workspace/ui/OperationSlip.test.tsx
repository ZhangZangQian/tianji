import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import i18n from '@/shared/i18n'
import { OperationSlip } from './OperationSlip'
import styles from './OperationSlip.module.css'

describe('OperationSlip', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en-US')
  })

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
    expect(header).not.toHaveClass(styles['opSlip__head--interactive'])
    expect(header?.querySelector(`[class="${styles.opSlip__chev}"]`)).toBeNull()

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
    expect(header).toHaveClass(styles['opSlip__head--interactive'])
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Arguments')).toBeNull()
    expect(screen.queryByText('Result')).toBeNull()

    await user.click(header)

    expect(header).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Arguments')).toBeInTheDocument()
    expect(screen.getByText('Result')).toBeInTheDocument()
    expect(container.querySelectorAll('.tj-json-key')).toHaveLength(2)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()

    await user.keyboard('{Enter}')

    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Arguments')).toBeNull()
    expect(screen.queryByText('Result')).toBeNull()
  })

  it('localizes tool-call status and detail labels in Chinese', async () => {
    const user = userEvent.setup()
    await i18n.changeLanguage('zh-CN')
    const { rerender } = render(
      <OperationSlip
        toolCall={{ callId: 'call-1', toolName: 'inspect_logs', status: 'proposed' }}
      />,
    )

    expect(screen.getByText('已提议')).toBeInTheDocument()
    expect(screen.queryByText('proposed')).not.toBeInTheDocument()

    rerender(
      <OperationSlip
        toolCall={{
          callId: 'call-1',
          toolName: 'inspect_logs',
          status: 'completed',
          arguments: { query: 'payments' },
          result: { ok: true },
        }}
      />,
    )
    await user.click(screen.getByRole('button'))

    expect(screen.getByText('已完成')).toBeInTheDocument()
    expect(screen.getByText('参数')).toBeInTheDocument()
    expect(screen.getByText('结果')).toBeInTheDocument()
    expect(screen.queryByText(/completed|arguments|result/i)).not.toBeInTheDocument()
  })
})
