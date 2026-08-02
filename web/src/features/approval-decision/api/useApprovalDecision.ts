import { useMutation } from '@tanstack/react-query'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { apiRequest } from '@/shared/api/api-client'

export function useApprovalDecision() {
  return useMutation({
    mutationFn: async ({ approvalId, approved }: { approvalId: string; approved: boolean }) => {
      const token = useAuthStore.getState().token
      if (!token) throw new Error('Bearer token required')
      return apiRequest<{ id: string; status: string }>(
        `/v1/approvals/${encodeURIComponent(approvalId)}/decision`,
        { method: 'POST', token, json: { approved } },
      )
    },
  })
}
