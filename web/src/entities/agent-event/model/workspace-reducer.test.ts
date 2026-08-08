import { describe, expect, it } from 'vitest'

import type { AgentEventPayload, WorkspaceState } from './types'
import { createInitialWorkspaceState, workspaceReducer } from './workspace-reducer'

function submit(text = 'Check clusters'): WorkspaceState {
  return workspaceReducer(createInitialWorkspaceState(), { type: 'message_submitted', text })
}

function agentEvent(
  state: WorkspaceState,
  position: number,
  event: AgentEventPayload,
): WorkspaceState {
  return workspaceReducer(state, { type: 'agent_event', position, event })
}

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

  it('preserves the full semantic sequence and updates the proposed tool in place', () => {
    let state = submit()
    state = agentEvent(state, 1, { type: 'reasoning_delta', text: 'I should inspect health.' })
    state = agentEvent(state, 2, { type: 'message_delta', text: 'I will inspect the clusters.' })
    state = agentEvent(state, 3, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: { kind: 'cluster' },
    })
    state = agentEvent(state, 4, {
      type: 'tool_call_completed',
      call_id: 'call-1',
      tool_name: 'discover',
      result: { summary: '2 clusters', evidence_refs: ['evidence:cluster-health'] },
    })
    state = agentEvent(state, 5, { type: 'reasoning_delta', text: 'The result is healthy.' })
    state = agentEvent(state, 6, {
      type: 'message_delta',
      text: 'Both clusters are healthy.',
      evidence_refs: ['evidence:answer'],
    })

    expect(state.timeline.map((item) => item.kind)).toEqual([
      'message',
      'reasoning',
      'message',
      'tool-call',
      'reasoning',
      'message',
    ])
    expect(state.timeline[0]).toMatchObject({ author: 'user', text: 'Check clusters' })
    expect(state.timeline[3]).toMatchObject({
      callId: 'call-1',
      status: 'completed',
      evidence: ['evidence:cluster-health'],
    })
    expect(state.timeline[4]).toMatchObject({ text: 'The result is healthy.' })
    expect(state.timeline[5]).toMatchObject({
      text: 'Both clusters are healthy.',
      evidence: ['evidence:answer'],
    })
  })

  it('places a proposed tool before one fresh trailing agent placeholder', () => {
    const state = agentEvent(submit(), 2, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: {},
    })

    expect(state.timeline.map((item) => item.kind)).toEqual(['message', 'tool-call', 'message'])
    expect(state.timeline.at(-1)).toMatchObject({ author: 'agent', text: '' })
  })

  it('keeps two consecutive tool proposals before one trailing agent placeholder', () => {
    let state = agentEvent(submit(), 2, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: {},
    })
    state = agentEvent(state, 3, {
      type: 'tool_call_proposed',
      call_id: 'call-2',
      tool_name: 'inspect',
      arguments: {},
    })

    expect(state.timeline.map((item) => item.kind)).toEqual([
      'message',
      'tool-call',
      'tool-call',
      'message',
    ])
    expect(state.timeline.at(-1)).toMatchObject({ author: 'agent', text: '' })
  })

  it('merges adjacent reasoning chunks and keeps one trailing agent placeholder', () => {
    let state = agentEvent(submit(), 2, { type: 'reasoning_delta', text: 'A' })
    state = agentEvent(state, 3, { type: 'reasoning_delta', text: 'B' })

    expect(state.timeline.map((item) => item.kind)).toEqual(['message', 'reasoning', 'message'])
    expect(state.timeline[1]).toMatchObject({ text: 'AB' })
    expect(state.timeline.at(-1)).toMatchObject({ author: 'agent', text: '' })
  })

  it.each(['run_finished', 'run_failed', 'run_cancelled'])('%s removes an unresolved agent placeholder', (type) => {
    const state = agentEvent(submit(), 2, { type })

    expect(state.timeline).toEqual([
      expect.objectContaining({ kind: 'message', author: 'user', text: 'Check clusters' }),
    ])
  })

  it('attaches evidence from a JSON-string tool result without throwing on malformed JSON', () => {
    let state = agentEvent(submit(), 2, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: {},
    })
    state = agentEvent(state, 3, {
      type: 'tool_call_completed',
      call_id: 'call-1',
      result: '{"summary":"healthy","evidence_refs":["evidence:cluster-health"]}',
    })
    state = agentEvent(state, 4, {
      type: 'tool_call_completed',
      call_id: 'missing',
      result: '{not-json',
    })

    expect(state.timeline[1]).toMatchObject({ evidence: ['evidence:cluster-health'] })
  })

  it('preserves proposal name and arguments when completion omits them', () => {
    let state = agentEvent(submit(), 2, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: { kind: 'cluster' },
    })
    state = agentEvent(state, 3, {
      type: 'tool_call_completed',
      call_id: 'call-1',
      result: { summary: 'healthy' },
    })

    expect(state.timeline[1]).toMatchObject({
      kind: 'tool-call',
      toolName: 'discover',
      arguments: { kind: 'cluster' },
      status: 'completed',
    })
  })

  it('does not invent a tool card for an unmatched completion', () => {
    const state = agentEvent(submit(), 2, {
      type: 'tool_call_completed',
      call_id: 'missing',
      result: { summary: 'orphan' },
    })

    expect(state.timeline.map((item) => item.kind)).toEqual(['message', 'message'])
  })

  it('attaches direct evidence to reasoning and tool proposal owners', () => {
    let state = agentEvent(submit(), 2, {
      type: 'reasoning_delta',
      text: 'Inspect signals.',
      evidence_refs: ['evidence:reasoning'],
    })
    state = agentEvent(state, 3, {
      type: 'tool_call_proposed',
      call_id: 'call-1',
      tool_name: 'discover',
      arguments: {},
      evidence: ['evidence:proposal'],
    })

    expect(state.timeline[1]).toMatchObject({ evidence: ['evidence:reasoning'] })
    expect(state.timeline[2]).toMatchObject({ evidence: ['evidence:proposal'] })
  })

  it('local cancellation removes the unresolved agent placeholder', () => {
    const state = workspaceReducer(submit(), { type: 'cancelled' })

    expect(state.timeline).toEqual([
      expect.objectContaining({ kind: 'message', author: 'user', text: 'Check clusters' }),
    ])
  })

  it('approval removes the reasoning placeholder before a later answer', () => {
    let state = agentEvent(submit(), 2, { type: 'reasoning_delta', text: 'Need approval.' })
    state = agentEvent(state, 3, {
      type: 'approval_needed',
      request: { approval_id: 'approval-1', summary: 'Restart cluster' },
    })
    state = agentEvent(state, 4, { type: 'message_delta', text: 'Approval requested.' })

    expect(state.timeline.map((item) => item.kind)).toEqual([
      'message',
      'reasoning',
      'approval',
      'message',
    ])
    expect(
      state.timeline.filter(
        (item) => item.kind === 'message' && item.author === 'agent' && item.text === '',
      ),
    ).toHaveLength(0)
  })

  it('terminal event after approval does not retain the reasoning placeholder', () => {
    let state = agentEvent(submit(), 2, { type: 'reasoning_delta', text: 'Need approval.' })
    state = agentEvent(state, 3, {
      type: 'approval_needed',
      request: { approval_id: 'approval-1', summary: 'Restart cluster' },
    })
    state = agentEvent(state, 4, { type: 'run_finished' })

    expect(state.timeline.map((item) => item.kind)).toEqual(['message', 'reasoning', 'approval'])
  })

  it('keeps A1, B1, A2, B2 in submission order', () => {
    let state = submit('A1')
    state = agentEvent(state, 2, { type: 'message_delta', text: 'B1' })
    state = workspaceReducer(state, { type: 'message_submitted', text: 'A2' })
    state = agentEvent(state, 5, { type: 'message_delta', text: 'B2' })

    expect(
      state.timeline
        .filter((item) => item.kind === 'message')
        .map((item) => item.text),
    ).toEqual(['A1', 'B1', 'A2', 'B2'])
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
