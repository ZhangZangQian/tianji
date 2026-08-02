import { apiRequest } from '@/shared/api/api-client'

export const operationKeys = {
  all: ['operations'] as const,
  detail: (id: string) => ['operations', id] as const,
}

export type Operation = { id: string; run_id: string; tool_name: string; status: string; outcome?: string | null }

export function getOperation(token: string, operationId: string): Promise<Operation> {
  return apiRequest(`/v1/operations/${encodeURIComponent(operationId)}`, { token })
}
