import { describe, expect, it } from 'vitest'

import { toneForStatus } from './run-state'

describe('toneForStatus', () => {
  it.each([
    ['idle', 'neutral'],
    ['creating-conversation', 'neutral'],
    ['queued', 'neutral'],
    ['streaming', 'running'],
    ['cancellation-requested', 'running'],
    ['reconnecting', 'neutral'],
    ['waiting-approval', 'warning'],
    ['operation-terminal', 'neutral'],
    ['completed', 'success'],
    ['failed', 'success'],
    ['cancelled', 'success'],
  ] as const)('maps %s to the %s status-badge kind', (status, tone) => {
    expect(toneForStatus(status)).toBe(tone)
  })
})
