import { describe, expect, it } from 'vitest'

import { createInitialWorkspaceState, sortTimeline, workspaceReducer } from './workspace-reducer'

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

    expect(replayed.timeline.at(-1)).toMatchObject({ kind: 'message', author: 'agent', text: 'hello' })
    expect(replayed.lastEventId).toBe(7)
  })

  it('interleaves tool calls chronologically before the anchored agent reply', () => {
    const submitted = workspaceReducer(createInitialWorkspaceState(), {
      type: 'message_submitted',
      text: '现在有 k8s 集群吗',
    })
    const proposed = workspaceReducer(submitted, {
      type: 'agent_event',
      position: 2,
      event: { type: 'tool_call_proposed', call_id: 'call-1', tool_name: 'discover', arguments: {} },
    })
    const completed = workspaceReducer(proposed, {
      type: 'agent_event',
      position: 3,
      event: {
        type: 'tool_call_completed',
        call_id: 'call-1',
        tool_name: 'discover',
        result: '{"data":{"clusters":[]}}',
      },
    })
    const delta = workspaceReducer(completed, {
      type: 'agent_event',
      position: 4,
      event: { type: 'message_delta', text: '当前没有可用集群' },
    })

    // Append order keeps the submit-time placeholder before later events…
    expect(delta.timeline.map((item) => item.kind)).toEqual(['message', 'message', 'tool-call'])
    // …but position-based ordering places the tool call before the anchored agent reply.
    const ordered = sortTimeline(delta.timeline)
    expect(ordered.map((item) => item.kind)).toEqual(['message', 'tool-call', 'message'])
    expect(ordered[0]).toMatchObject({ kind: 'message', author: 'user', text: '现在有 k8s 集群吗' })
    expect(ordered[1]).toMatchObject({ kind: 'tool-call', callId: 'call-1', status: 'completed' })
    expect(ordered[2]).toMatchObject({ kind: 'message', author: 'agent', text: '当前没有可用集群' })
    // The agent reply anchors at its first delta; the tool call anchors at proposal.
    expect(ordered[1].position).toBe(2)
    expect(ordered[2].position).toBe(4)
  })

  it('sorts pending null-position items (placeholder agent message) before tool calls', () => {
    const submitted = workspaceReducer(createInitialWorkspaceState(), {
      type: 'message_submitted',
      text: 'hi',
    })
    const proposed = workspaceReducer(submitted, {
      type: 'agent_event',
      position: 2,
      event: { type: 'tool_call_proposed', call_id: 'call-1', tool_name: 'discover', arguments: {} },
    })

    const ordered = sortTimeline(proposed.timeline)
    expect(ordered.map((item) => item.kind)).toEqual(['message', 'message', 'tool-call'])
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
