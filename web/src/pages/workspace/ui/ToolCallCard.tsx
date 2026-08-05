import { Card, Descriptions, Tag, Typography } from 'antd'

import type { WorkspaceToolCall } from '@/entities/agent-event/model/types'

export function ToolCallCard({ toolCall }: { toolCall: WorkspaceToolCall }) {
  return (
    <Card size="small" title={toolCall.toolName} extra={<Tag>{toolCall.status}</Tag>}>
      <Descriptions column={1} size="small">
        <Descriptions.Item label="Arguments">
          <Typography.Text code style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
            {boundedJson(toolCall.arguments)}
          </Typography.Text>
        </Descriptions.Item>
        {toolCall.status === 'completed' && (
          <Descriptions.Item label="Result">
            <Typography.Text code style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {boundedJson(toolCall.result)}
            </Typography.Text>
          </Descriptions.Item>
        )}
      </Descriptions>
    </Card>
  )
}

function boundedJson(value: unknown): string {
  const rendered = typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
  return rendered.length > 8_000 ? `${rendered.slice(0, 8_000)}…` : rendered
}
