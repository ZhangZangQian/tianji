import { Alert } from 'antd'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'

export function ConnectionBanner({ status, error }: { status: WorkspaceStatus; error: string | null }) {
  if (error) return <Alert type="error" showIcon title={error} />
  if (status === 'reconnecting') return <Alert type="warning" showIcon title="Reconnecting to the Run stream…" />
  if (status === 'creating-conversation') return <Alert type="info" showIcon title="Creating conversation…" />
  return null
}
