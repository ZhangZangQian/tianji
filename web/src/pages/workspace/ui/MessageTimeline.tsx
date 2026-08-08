import { Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

import { ReasoningBlock } from './ReasoningBlock'
import { TimelineEvidence } from './TimelineEvidence'
import { ToolCallCard } from './ToolCallCard'

export function EmptyPrompt({ onSuggestion }: { onSuggestion(text: string): void }) {
  const { t } = useTranslation()
  return (
    <section className="tj-empty">
      <h2>{t('workspace.emptyTitle')}</h2>
      <p>{t('workspace.emptyBody')}</p>
      <div className="tj-empty__prompts">
        <button type="button" onClick={() => onSuggestion(t('workspace.suggestionRestart'))}>
          {t('workspace.suggestionRestart')}
        </button>
        <button type="button" onClick={() => onSuggestion(t('workspace.suggestionCpu'))}>
          {t('workspace.suggestionCpu')}
        </button>
        <button type="button" onClick={() => onSuggestion(t('workspace.suggestionChanges'))}>
          {t('workspace.suggestionChanges')}
        </button>
      </div>
    </section>
  )
}

function MessageRow({
  author,
  children,
  timestamp,
}: {
  author: 'user' | 'agent'
  children: React.ReactNode
  timestamp?: string
}) {
  const { t } = useTranslation()
  const authorLabel = author === 'user' ? t('workspace.you') : t('workspace.agent')
  return (
    <article
      className={`tj-ev tj-ev--${author}`}
      aria-label={`${authorLabel} message`}
      data-timeline-kind="message"
    >
      <div className="tj-ev__body">
        <span className="tj-ev__meta">
          <span>{authorLabel}</span>
          {timestamp && <time>{timestamp}</time>}
        </span>
        {children}
      </div>
    </article>
  )
}

export function MessageTimeline({
  items,
  onSuggestion,
}: {
  items: WorkspaceTimelineItem[]
  approvalsDisabled?: boolean
  onApprovalDecision?(id: string, approved: boolean): Promise<void>
  onSuggestion?(text: string): void
}) {
  const { t } = useTranslation()
  const timeline = items.filter((item) => item.kind !== 'approval')
  if (timeline.length === 0) {
    return (
      <div aria-live="polite">
        <EmptyPrompt onSuggestion={onSuggestion ?? (() => undefined)} />
      </div>
    )
  }
  return (
    <Flex vertical gap={12} aria-live="polite">
      {timeline.map((item) => {
        if (item.kind === 'reasoning') {
          return <ReasoningBlock key={item.id} reasoning={item} />
        }
        if (item.kind === 'tool-call') {
          return <ToolCallCard key={`${item.callId}-${item.position}`} tool={item} />
        }
        return (
          <MessageRow key={item.id} author={item.author}>
            {item.text ? (
              <div className="tj-ev__txt">
                <MarkdownMessage text={item.text} />
              </div>
            ) : (
              <div className="tj-ev__txt">
                <span className="tj-think">
                  {t('workspace.waiting')}
                  <span className="tj-think__cursor" aria-hidden="true" />
                </span>
              </div>
            )}
            <TimelineEvidence evidence={item.evidence} />
          </MessageRow>
        )
      })}
    </Flex>
  )
}
