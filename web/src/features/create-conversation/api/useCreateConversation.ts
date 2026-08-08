import { useMutation, useQueryClient } from '@tanstack/react-query'

import {
  conversationKeys,
  createConversation,
  type ConversationScope,
} from '@/entities/conversation/api/conversations'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function useCreateConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (scope: ConversationScope) => {
      const token = useAuthStore.getState().token
      if (!token) throw new Error('Bearer token required')
      return createConversation(token, scope)
    },
    onSuccess: (conversation) => client.setQueryData(conversationKeys.detail(conversation.id), conversation),
  })
}
