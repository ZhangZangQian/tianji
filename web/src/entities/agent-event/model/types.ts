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
  id: string
  author: 'user' | 'agent'
  text: string
}

export type WorkspaceToolCall = {
  callId: string
  toolName: string
  status: 'proposed' | 'completed'
  arguments?: unknown
  result?: unknown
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
  messages: WorkspaceMessage[]
  toolCalls: WorkspaceToolCall[]
  approvals: WorkspaceApproval[]
  evidence: string[]
  activities: WorkspaceActivity[]
  operation: WorkspaceOperation | null
  lastEventId: number | null
  error: string | null
  budget: Record<string, unknown> | null
  connection: WorkspaceConnectionStatus
}
