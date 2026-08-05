import { Empty, Flex, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

import { ApprovalCard } from '@/entities/approval/ui/ApprovalCard'
import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'
import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { ToolCallCard } from '@/pages/workspace/ui/ToolCallCard'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

export function MessageTimeline({
  items,
  approvalsDisabled,
  onApprovalDecision,
}: {
  items: WorkspaceTimelineItem[]
  approvalsDisabled: boolean
  onApprovalDecision(id: string, approved: boolean): Promise<void>
}) {
  const { t } = useTranslation()
  const timeline = sortTimeline(items)
  if (timeline.length === 0) {
    return <Empty description={t('workspace.startPrompt')} image={Empty.PRESENTED_IMAGE_SIMPLE} />
  }
  return (
    <Flex vertical gap={12} aria-live="polite">
      {timeline.map((item) => {
        if (item.kind === 'tool-call') {
          return <ToolCallCard key={item.callId} toolCall={item} />
        }
        if (item.kind === 'approval') {
          return (
            <ApprovalCard
              key={item.id}
              approval={item}
              disabled={approvalsDisabled}
              onDecision={onApprovalDecision}
            />
          )
        }
        return (
          <article key={item.id} aria-label={`${item.author} message`}>
            <Typography.Text strong>
              {item.author === 'user' ? t('workspace.you') : t('workspace.agent')}
            </Typography.Text>
            {item.text ? (
              <MarkdownMessage text={item.text} />
            ) : (
              <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
                {t('workspace.waiting')}
              </Typography.Paragraph>
            )}
          </article>
        )
      })}
    </Flex>
  )
}
