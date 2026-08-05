import { useQuery } from '@tanstack/react-query'

import { executorKeys, getAdminExecutors } from '@/entities/executor/api/executors'
import { useAuthStore } from '@/shared/auth/auth-store'

function requireBearerToken(): string {
  const token = useAuthStore.getState().token
  if (!token) throw new Error('Bearer token required')
  return token
}

export function useExecutorConnections() {
  const token = useAuthStore((state) => state.token)
  return useQuery({
    queryKey: executorKeys.all,
    queryFn: () => getAdminExecutors(requireBearerToken()),
    enabled: Boolean(token),
  })
}
