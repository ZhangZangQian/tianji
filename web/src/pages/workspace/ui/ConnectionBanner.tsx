import { Alert } from 'antd'
import { useTranslation } from 'react-i18next'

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
  const { t } = useTranslation()
  if (error) return <Alert type="error" showIcon title={error} />
  if (connection === 'auth-error') return <Alert type="error" showIcon title={t('workspace.authError')} />
  if (connection === 'offline') return <Alert type="warning" showIcon title={t('workspace.offline')} />
  if (connection === 'terminal') return <Alert type="success" showIcon title={t('workspace.terminal')} />
  if (status === 'reconnecting') return <Alert type="warning" showIcon title={t('workspace.reconnecting')} />
  if (status === 'creating-conversation') return <Alert type="info" showIcon title={t('workspace.creatingConversation')} />
  return null
}
