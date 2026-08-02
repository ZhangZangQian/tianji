import { useMutation, useQueryClient } from '@tanstack/react-query'

import { runKeys, sendMessage } from '@/entities/run/api/runs'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function useSendMessage() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ conversationId, text }: { conversationId: string; text: string }) => {
      const token = useAuthStore.getState().token
      if (!token) throw new Error('Bearer token required')
      return sendMessage(token, conversationId, text)
    },
    onSuccess: (run) => client.setQueryData(runKeys.detail(run.id), run),
  })
}
