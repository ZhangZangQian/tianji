import type { ExecutorConnection } from '@/entities/executor/model/types'
import { apiRequest } from '@/shared/api/api-client'

export const executorKeys = {
  all: ['admin', 'executors'] as const,
}

export function getAdminExecutors(token: string): Promise<ExecutorConnection[]> {
  return apiRequest('/v1/admin/executors', { token })
}
