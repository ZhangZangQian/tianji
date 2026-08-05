import i18n from '@/shared/i18n'

import type {
  AgentEventPayload,
  WorkspaceActivity,
  WorkspaceApproval,
  WorkspaceConnectionStatus,
  WorkspaceOperation,
  WorkspaceState,
  WorkspaceStatus,
  WorkspaceTimelineItem,
  WorkspaceToolCall,
} from './types'

export type WorkspaceAction =
  | { type: 'conversation_creating' }
  | { type: 'message_submitted'; text: string }
  | { type: 'agent_event'; position: number; event: AgentEventPayload }
  | { type: 'connection_changed'; status: Exclude<WorkspaceConnectionStatus, 'idle'> }
  | { type: 'request_failed'; detail: string }
  | { type: 'cancellation_requested' }
  | { type: 'cancellation_failed'; status: WorkspaceStatus; detail: string }
  | { type: 'approval_decided'; id: string; approved: boolean }
  | { type: 'cancelled' }
  | { type: 'reset' }

export function createInitialWorkspaceState(): WorkspaceState {
  return {
    status: 'idle',
    timeline: [],
    evidence: [],
    activities: [],
    operation: null,
    lastEventId: null,
    error: null,
    budget: null,
    connection: 'idle',
  }
}

export function sortTimeline(items: WorkspaceTimelineItem[]): WorkspaceTimelineItem[] {
  return [...items].sort((a, b) => (a.position ?? -1) - (b.position ?? -1))
}

export function workspaceReducer(state: WorkspaceState, action: WorkspaceAction): WorkspaceState {
  if (action.type === 'reset') return createInitialWorkspaceState()
  if (action.type === 'conversation_creating') {
    return { ...state, status: 'creating-conversation', error: null }
  }
  if (action.type === 'message_submitted') {
    const suffix = String(
      state.timeline.filter((item) => item.kind === 'message' && item.author === 'user').length + 1,
    )
    return {
      ...state,
      status: 'queued',
      error: null,
      timeline: [
        ...state.timeline,
        { kind: 'message', position: null, id: `user-${suffix}`, author: 'user', text: action.text },
        { kind: 'message', position: null, id: `agent-${suffix}`, author: 'agent', text: '' },
      ],
    }
  }
  if (action.type === 'request_failed') {
    return { ...state, status: 'failed', error: action.detail, connection: 'error' }
  }
  if (action.type === 'cancellation_requested') {
    return { ...state, status: 'cancellation-requested', error: null, connection: 'idle' }
  }
  if (action.type === 'cancellation_failed') {
    return {
      ...state,
      status: action.status === 'cancellation-requested' ? 'streaming' : action.status,
      error: action.detail,
      connection: 'reconnecting',
    }
  }
  if (action.type === 'cancelled') {
    return { ...state, status: 'cancelled', error: null, connection: 'terminal' }
  }
  if (action.type === 'approval_decided') {
    return {
      ...state,
      timeline: state.timeline.map((item) =>
        item.kind === 'approval' && item.id === action.id
          ? { ...item, status: action.approved ? 'approved' : 'rejected' }
          : item,
      ),
    }
  }
  if (action.type === 'connection_changed') {
    if (action.status === 'reconnecting' || action.status === 'offline') {
      return { ...state, status: 'reconnecting', connection: action.status }
    }
    if (action.status === 'auth-error') {
      return { ...state, status: 'failed', error: null, connection: action.status }
    }
    if (action.status === 'error') {
      return {
        ...state,
        status: 'failed',
        error: i18n.t('workspace.runStreamFailed'),
        connection: action.status,
      }
    }
    return { ...state, connection: action.status }
  }
  if (state.lastEventId !== null && action.position <= state.lastEventId) return state
  return applyAgentEvent(state, action.position, action.event)
}

function applyAgentEvent(
  state: WorkspaceState,
  position: number,
  event: AgentEventPayload,
): WorkspaceState {
  const next: WorkspaceState = {
    ...state,
    lastEventId: position,
    error: null,
    evidence: mergeEvidence(state.evidence, event),
    operation: readOperation(event.operation) ?? state.operation,
  }
  if (event.type === 'run_started') return { ...next, status: 'streaming' }
  if (event.type === 'message_delta') {
    const text = typeof event.text === 'string' ? event.text : ''
    const timeline = [...next.timeline]
    let agentIndex = -1
    for (let i = timeline.length - 1; i >= 0; i--) {
      const item = timeline[i]
      if (item.kind === 'message' && item.author === 'agent') {
        agentIndex = i
        break
      }
    }
    if (agentIndex < 0) {
      timeline.push({ kind: 'message', position, id: `agent-event-${position}`, author: 'agent', text })
    } else {
      const current = timeline[agentIndex]
      if (current.kind === 'message') {
        timeline[agentIndex] = {
          ...current,
          position: current.position ?? position,
          text: current.text + text,
        }
      }
    }
    return { ...next, status: 'streaming', timeline }
  }
  if (event.type === 'tool_call_proposed') {
    const toolCall = readToolCall(event, 'proposed')
    if (!toolCall) return next
    return {
      ...next,
      status: 'streaming',
      timeline: [...next.timeline, { kind: 'tool-call', position, ...toolCall }],
    }
  }
  if (event.type === 'tool_call_completed') {
    const toolCall = readToolCall(event, 'completed')
    if (!toolCall) return next
    const timeline = [...next.timeline]
    const existing = timeline.findIndex((item) => item.kind === 'tool-call' && item.callId === toolCall.callId)
    if (existing >= 0) {
      const item = timeline[existing]
      if (item.kind === 'tool-call') timeline[existing] = { ...item, ...toolCall }
    } else {
      timeline.push({ kind: 'tool-call', position, ...toolCall })
    }
    return { ...next, status: 'streaming', timeline }
  }
  if (event.type === 'approval_needed') {
    const approval = readApproval(event.request)
    if (!approval) return { ...next, status: 'waiting-approval' }
    return {
      ...next,
      status: 'waiting-approval',
      timeline: [...next.timeline, { kind: 'approval', position, ...approval }],
    }
  }
  if (event.type === 'operation_updated' || next.operation !== state.operation) {
    const status = next.operation?.status ?? ''
    if (['succeeded', 'failed', 'cancelled', 'inconclusive', 'completed'].includes(status)) {
      return { ...next, status: 'operation-terminal' }
    }
  }
  if (event.type === 'run_cancelled') return { ...next, status: 'cancelled' }
  if (event.type === 'run_failed') {
    return { ...next, status: 'failed', error: safeString(event.error) ?? i18n.t('workspace.runFailed') }
  }
  if (event.type === 'run_finished') {
    const budget = isRecord(event.consumed_budget) ? event.consumed_budget : null
    return { ...next, status: 'completed', budget }
  }
  const activity: WorkspaceActivity = {
    id: `event-${position}`,
    label: event.type.replaceAll('_', ' '),
    detail: safeString(event.detail),
  }
  return { ...next, activities: [...next.activities, activity] }
}

function readToolCall(event: AgentEventPayload, status: WorkspaceToolCall['status']): WorkspaceToolCall | null {
  if (typeof event.call_id !== 'string') return null
  return {
    callId: event.call_id,
    toolName: typeof event.tool_name === 'string' ? event.tool_name : i18n.t('workspace.toolCall'),
    status,
    arguments: event.arguments,
    result: event.result,
  }
}

function readApproval(value: unknown): WorkspaceApproval | null {
  if (!isRecord(value)) return null
  const id = typeof value.approval_id === 'string' ? value.approval_id : value.id
  if (typeof id !== 'string') return null
  const summary = typeof value.summary === 'string' ? value.summary : JSON.stringify(value)
  return { id, summary, status: 'pending' }
}

function readOperation(value: unknown): WorkspaceOperation | null {
  if (!isRecord(value) || typeof value.id !== 'string' || typeof value.status !== 'string') return null
  return {
    id: value.id,
    tool_name: typeof value.tool_name === 'string' ? value.tool_name : i18n.t('workspace.operation'),
    status: value.status,
    outcome: typeof value.outcome === 'string' || value.outcome === null ? value.outcome : null,
  }
}

function mergeEvidence(existing: string[], event: AgentEventPayload): string[] {
  const values = [event.evidence, event.evidence_refs]
  if (isRecord(event.result)) values.push(event.result.evidence_refs)
  const found = values.flatMap((value) => extractUris(value))
  return [...new Set([...existing, ...found])]
}

function extractUris(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (typeof item === 'string') return [item]
    if (isRecord(item) && typeof item.uri === 'string') return [item.uri]
    return []
  })
}

function safeString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}
