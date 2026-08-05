import { Empty, Flex, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

import type { WorkspaceMessage } from '@/entities/agent-event/model/types'

export function MessageTimeline({ messages }: { messages: WorkspaceMessage[] }) {
  const { t } = useTranslation()
  if (messages.length === 0) {
    return <Empty description={t('workspace.startPrompt')} image={Empty.PRESENTED_IMAGE_SIMPLE} />
  }
  return (
    <Flex vertical gap={12} aria-live="polite">
      {messages.map((message) => (
        <article key={message.id} aria-label={`${message.author} message`}>
          <Typography.Text strong>{message.author === 'user' ? t('workspace.you') : t('workspace.agent')}</Typography.Text>
          <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
            {message.text || t('workspace.waiting')}
          </Typography.Paragraph>
        </article>
      ))}
    </Flex>
  )
}
