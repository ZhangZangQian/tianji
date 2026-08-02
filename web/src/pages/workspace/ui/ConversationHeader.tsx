import { Button, Flex, Input, Tag, Typography } from 'antd'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'

import { formatStatus } from './status'

export function ConversationHeader({
  token,
  status,
  onTokenChange,
  onNewSession,
}: {
  token: string
  status: WorkspaceStatus
  onTokenChange(token: string): void
  onNewSession(): void
}) {
  return (
    <Flex vertical gap={12}>
      <Flex align="center" justify="space-between" wrap>
        <div>
          <Typography.Title id="workspace-title" level={2} style={{ marginBottom: 0 }}>
            Agent workspace
          </Typography.Title>
          <Typography.Text type="secondary">Authenticated operational reasoning and governed actions</Typography.Text>
        </div>
        <Flex align="center" gap={8}>
          <Tag color={status === 'failed' ? 'error' : status === 'completed' ? 'success' : 'blue'}>
            {formatStatus(status)}
          </Tag>
          <Button onClick={onNewSession}>New session</Button>
        </Flex>
      </Flex>
      <Input.Password
        aria-label="Short-lived bearer token"
        autoComplete="off"
        placeholder="Paste a short-lived bearer token"
        value={token}
        onChange={(event) => onTokenChange(event.target.value)}
      />
    </Flex>
  )
}
