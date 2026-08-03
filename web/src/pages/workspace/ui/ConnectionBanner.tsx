import { Alert } from 'antd'

import type { WorkspaceConnectionStatus, WorkspaceStatus } from '@/entities/agent-event/model/types'

export function ConnectionBanner({
  status,
  error,
  connection,
}: {
  status: WorkspaceStatus
  error: string | null
  connection: WorkspaceConnectionStatus
}) {
  if (error) return <Alert type="error" showIcon title={error} />
  if (connection === 'auth-error') return <Alert type="error" showIcon title="Stream access was denied." />
  if (connection === 'offline') return <Alert type="warning" showIcon title="You are offline. Reconnecting when available." />
  if (connection === 'terminal') return <Alert type="success" showIcon title="Run stream ended." />
  if (status === 'reconnecting') return <Alert type="warning" showIcon title="Reconnecting to the Run stream…" />
  if (status === 'creating-conversation') return <Alert type="info" showIcon title="Creating conversation…" />
  return null
}
