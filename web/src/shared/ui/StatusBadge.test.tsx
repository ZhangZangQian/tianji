import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { StatusBadge, type StatusKind } from './StatusBadge'

const cases: Array<{ kind: StatusKind; label: string }> = [
  { kind: 'success', label: 'Completed' },
  { kind: 'warning', label: 'Pending' },
  { kind: 'error', label: 'Failed' },
  { kind: 'info', label: 'Queued' },
  { kind: 'neutral', label: 'Cancelled' },
  { kind: 'running', label: 'Running' },
]

describe('StatusBadge', () => {
  it.each(cases)('renders $kind as an inline status with its semantic class', ({ kind, label }) => {
    render(<StatusBadge kind={kind}>{label}</StatusBadge>)

    const badge = screen.getByRole('status')
    expect(badge.tagName).toBe('SPAN')
    expect(badge).toHaveTextContent(label)
    expect(badge.className).toMatch(/statusBadge/)
    expect(badge.className).toMatch(new RegExp(kind))
  })
})
