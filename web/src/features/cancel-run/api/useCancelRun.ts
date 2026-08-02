import { useMutation, useQueryClient } from '@tanstack/react-query'

import { cancelRun, runKeys } from '@/entities/run/api/runs'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function useCancelRun() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (runId: string) => {
      const token = useAuthStore.getState().token
      if (!token) throw new Error('Bearer token required')
      return cancelRun(token, runId)
    },
    onSuccess: (run) => client.setQueryData(runKeys.detail(run.id), run),
  })
}
