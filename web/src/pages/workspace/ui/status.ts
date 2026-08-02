import type { WorkspaceStatus } from '@/entities/agent-event/model/types'

export function formatStatus(status: WorkspaceStatus): string {
  if (status === 'idle') return 'No active Run'
  return status.replaceAll('-', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}
