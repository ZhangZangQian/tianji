import { apiRequest } from '@/shared/api/api-client'

export const runKeys = {
  all: ['runs'] as const,
  detail: (id: string) => ['runs', id] as const,
}

export type AgentRun = { id: string; conversation_id: string; status: string; outcome?: string | null }

export function sendMessage(token: string, conversationId: string, text: string): Promise<AgentRun> {
  return apiRequest(`/v1/conversations/${encodeURIComponent(conversationId)}/messages`, {
    method: 'POST',
    token,
    json: { text },
  })
}

export function cancelRun(token: string, runId: string): Promise<AgentRun> {
  return apiRequest(`/v1/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST', token })
}
