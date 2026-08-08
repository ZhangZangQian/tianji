import { useQuery } from '@tanstack/react-query'

import {
  getWorkspaceTargets,
  workspaceTargetKeys,
} from '@/entities/conversation/api/workspace-targets'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function useWorkspaceTargets() {
  const token = useAuthStore((state) => state.token)
  return useQuery({
    queryKey: workspaceTargetKeys.all,
    queryFn: () => {
      const currentToken = useAuthStore.getState().token
      if (!currentToken) throw new Error('Bearer token required')
      return getWorkspaceTargets(currentToken)
    },
    enabled: Boolean(token),
  })
}
