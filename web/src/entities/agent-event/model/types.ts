export type WorkspaceStatus =
  | 'idle'
  | 'creating-conversation'
  | 'queued'
  | 'streaming'
  | 'cancellation-requested'
  | 'reconnecting'
  | 'waiting-approval'
  | 'operation-terminal'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type WorkspaceConnectionStatus =
  | 'idle'
  | 'connecting'
  | 'open'
  | 'reconnecting'
  | 'offline'
  | 'terminal'
  | 'auth-error'
  | 'error'

export type AgentEventPayload = {
  type: string
  [key: string]: unknown
}

export type WorkspaceMessage = {
  kind: 'message'
  position: number | null
  id: string
  author: 'user' | 'agent'
  text: string
  evidence: string[]
}

export type WorkspaceReasoning = {
  kind: 'reasoning'
  position: number
  id: string
  text: string
}

export type WorkspaceTimelineItem =
  | WorkspaceMessage
  | WorkspaceReasoning
  | {
      kind: 'tool-call'
      position: number
      callId: string
      toolName: string
      status: 'proposed' | 'completed'
      arguments?: unknown
      result?: unknown
      evidence: string[]
    }
  | { kind: 'approval'; position: number; id: string; summary: string; status: 'pending' | 'approved' | 'rejected' }

export type WorkspaceToolCall = {
  callId: string
  toolName: string
  status: 'proposed' | 'completed'
  arguments?: unknown
  result?: unknown
  evidence: string[]
}

export type WorkspaceApproval = {
  id: string
  summary: string
  status: 'pending' | 'approved' | 'rejected'
}

export type WorkspaceOperation = {
  id: string
  tool_name: string
  status: string
  outcome?: string | null
}

export type WorkspaceActivity = {
  id: string
  label: string
  detail?: string
}

export type WorkspaceState = {
  status: WorkspaceStatus
  timeline: WorkspaceTimelineItem[]
  evidence: string[]
  activities: WorkspaceActivity[]
  operation: WorkspaceOperation | null
  lastEventId: number | null
  error: string | null
  budget: Record<string, unknown> | null
  connection: WorkspaceConnectionStatus
}
