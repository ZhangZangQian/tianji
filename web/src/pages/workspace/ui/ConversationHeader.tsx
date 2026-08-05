import { Button, Flex, Input, Tag, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import type { ConversationScope } from '@/entities/conversation/api/conversations'

import { formatStatus } from './status'

export function ConversationHeader({
  token,
  status,
  scope,
  onTokenChange,
  onNewSession,
}: {
  token: string
  status: WorkspaceStatus
  scope: ConversationScope
  onTokenChange(token: string): void
  onNewSession(): void
}) {
  const { t } = useTranslation()
  return (
    <Flex vertical gap={12}>
      <Flex align="center" justify="space-between" wrap>
        <div>
          <Typography.Title id="workspace-title" level={2} style={{ marginBottom: 0 }}>
            {t('workspace.agentWorkspace')}
          </Typography.Title>
          <Typography.Text type="secondary">Authenticated operational reasoning and governed actions</Typography.Text>
        </div>
        <Flex align="center" gap={8}>
          <Tag color={status === 'failed' ? 'error' : status === 'completed' ? 'success' : 'blue'}>
            {formatStatus(status, t)}
          </Tag>
          <Button onClick={onNewSession}>{t('workspace.newSession')}</Button>
        </Flex>
      </Flex>
      <Flex gap={8} wrap aria-label="Target scope">
        <Typography.Text>{t('workspace.environment')} {scope.environment ?? t('workspace.notSelected')}</Typography.Text>
        <Typography.Text>{t('workspace.clusters')} {scope.cluster_ids.length ? scope.cluster_ids.join(', ') : t('workspace.allPermitted')}</Typography.Text>
        <Typography.Text>{t('workspace.namespaces')} {scope.namespaces.length ? scope.namespaces.join(', ') : t('workspace.allPermitted')}</Typography.Text>
      </Flex>
      <Input.Password
        aria-label="Short-lived bearer token"
        autoComplete="off"
        placeholder={t('workspace.tokenPlaceholder')}
        value={token}
        onChange={(event) => onTokenChange(event.target.value)}
      />
    </Flex>
  )
}
