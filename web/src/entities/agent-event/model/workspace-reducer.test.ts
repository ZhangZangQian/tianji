import { describe, expect, it } from 'vitest'

import { createInitialWorkspaceState, workspaceReducer } from './workspace-reducer'

describe('workspaceReducer', () => {
  it('represents the complete run presentation lifecycle', () => {
    const initial = createInitialWorkspaceState()
    const creating = workspaceReducer(initial, { type: 'conversation_creating' })
    const queued = workspaceReducer(creating, { type: 'message_submitted', text: 'Investigate' })
    const streaming = workspaceReducer(queued, {
      type: 'agent_event',
      position: 1,
      event: { type: 'run_started', run_id: 'run-1' },
    })
    const reconnecting = workspaceReducer(streaming, {
      type: 'connection_changed',
      status: 'reconnecting',
    })
    const waitingApproval = workspaceReducer(reconnecting, {
      type: 'agent_event',
      position: 2,
      event: {
        type: 'approval_needed',
        request: { approval_id: 'approval-1', summary: 'Restart payments' },
      },
    })
    const operationTerminal = workspaceReducer(waitingApproval, {
      type: 'agent_event',
      position: 3,
      event: {
        type: 'operation_updated',
        operation: { id: 'operation-1', tool_name: 'restart', status: 'succeeded', outcome: 'healthy' },
      },
    })

    expect(initial.status).toBe('idle')
    expect(creating.status).toBe('creating-conversation')
    expect(queued.status).toBe('queued')
    expect(streaming.status).toBe('streaming')
    expect(reconnecting.status).toBe('reconnecting')
    expect(waitingApproval.status).toBe('waiting-approval')
    expect(operationTerminal.status).toBe('operation-terminal')
  })

  it.each([
    ['run_cancelled', 'cancelled'],
    ['run_failed', 'failed'],
    ['run_finished', 'completed'],
  ] as const)('maps %s to the %s terminal presentation', (eventType, expectedStatus) => {
    const state = workspaceReducer(createInitialWorkspaceState(), {
      type: 'agent_event',
      position: 1,
      event: { type: eventType },
    })

    expect(state.status).toBe(expectedStatus)
  })

  it('deduplicates replayed event positions', () => {
    const first = workspaceReducer(createInitialWorkspaceState(), {
      type: 'agent_event',
      position: 7,
      event: { type: 'message_delta', text: 'hello' },
    })
    const replayed = workspaceReducer(first, {
      type: 'agent_event',
      position: 7,
      event: { type: 'message_delta', text: 'hello' },
    })

    expect(replayed.messages.at(-1)?.text).toBe('hello')
    expect(replayed.lastEventId).toBe(7)
  })

  it('keeps unknown events visible as safe generic activity', () => {
    const state = workspaceReducer(createInitialWorkspaceState(), {
      type: 'agent_event',
      position: 1,
      event: { type: 'future_event', detail: '<script>alert(1)</script>' },
    })

    expect(state.activities).toEqual([
      { id: 'event-1', label: 'future event', detail: '<script>alert(1)</script>' },
    ])
  })
})
