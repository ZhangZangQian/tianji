import { Empty, Flex, Typography } from 'antd'

import type { WorkspaceMessage } from '@/entities/agent-event/model/types'

export function MessageTimeline({ messages }: { messages: WorkspaceMessage[] }) {
  if (messages.length === 0) {
    return <Empty description="Ask an operational question to begin." image={Empty.PRESENTED_IMAGE_SIMPLE} />
  }
  return (
    <Flex vertical gap={12} aria-live="polite">
      {messages.map((message) => (
        <article key={message.id} aria-label={`${message.author} message`}>
          <Typography.Text strong>{message.author === 'user' ? 'You' : 'Agent'}</Typography.Text>
          <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
            {message.text || 'Waiting for Agent…'}
          </Typography.Paragraph>
        </article>
      ))}
    </Flex>
  )
}
