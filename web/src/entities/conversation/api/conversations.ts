import { apiRequest } from '@/shared/api/api-client'

export const conversationKeys = {
  all: ['conversations'] as const,
  detail: (id: string) => ['conversations', id] as const,
}

export type Conversation = { id: string; status: string; title?: string | null }

export function createConversation(token: string): Promise<Conversation> {
  return apiRequest('/v1/conversations', {
    method: 'POST',
    token,
    json: { scope: { cluster_ids: [], namespaces: [] } },
  })
}
