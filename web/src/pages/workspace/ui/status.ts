import type { TFunction } from 'i18next'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'

export function formatStatus(status: WorkspaceStatus, t: TFunction): string {
  if (status === 'idle') return t('workspace.noActiveRun')
  return status.replaceAll('-', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}
