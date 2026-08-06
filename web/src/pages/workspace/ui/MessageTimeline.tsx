import { Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import { spacingTokens } from '@/app/theme/tokens'
import { ApprovalGate } from '@/entities/approval/ui/ApprovalGate'
import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'
import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { OperationSlip } from '@/pages/workspace/ui/OperationSlip'
import { EmptyState } from '@/shared/ui/EmptyState'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

import styles from './MessageTimeline.module.css'

/** Invitation state: what to ask, and the governed-action promise. */
export function EmptyPrompt({ onSuggestion }: { onSuggestion(text: string): void }) {
  const { t } = useTranslation()
  return (
    <EmptyState
      title={t('workspace.emptyTitle')}
      description={t('workspace.emptyBody')}
      action={
        <div className={styles.msgTimeline__suggestions}>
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
      }
    />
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
  const label = author === 'user' ? t('workspace.you') : t('workspace.agent')
  return (
    <article
      className={`${styles.msgRow} ${styles[`msgRow--${author}`]}`}
      aria-label={`${label} — ${t('workspace.message')}`}
    >
      <span className={styles.msgRow__avatar} aria-hidden="true">
        {author === 'user' ? 'U' : 'T'}
      </span>
      <div className={styles.msgRow__body}>
        <span className={styles.msgRow__meta}>
          <span>{label}</span>
          {timestamp && <time>{timestamp}</time>}
        </span>
        {children}
      </div>
    </article>
  )
}

export function MessageTimeline({
  items,
  approvalsDisabled,
  onApprovalDecision,
  onSuggestion,
}: {
  items: WorkspaceTimelineItem[]
  approvalsDisabled: boolean
  onApprovalDecision(id: string, approved: boolean): Promise<void>
  onSuggestion?(text: string): void
}) {
  const { t } = useTranslation()
  const timeline = sortTimeline(items)
  if (timeline.length === 0) {
    return <EmptyPrompt onSuggestion={onSuggestion ?? (() => undefined)} />
  }
  return (
    <Flex vertical gap={spacingTokens.space4} aria-live="polite" className={styles.msgTimeline}>
      {timeline.map((item) => {
        if (item.kind === 'tool-call') {
          return <OperationSlip key={item.callId} toolCall={item} />
        }
        if (item.kind === 'approval') {
          return (
            <ApprovalGate
              key={item.id}
              approval={item}
              disabled={approvalsDisabled}
              onDecision={onApprovalDecision}
            />
          )
        }
        return (
          <MessageRow key={item.id} author={item.author}>
            {item.text ? (
              <div className={styles.msgRow__text}>
                <MarkdownMessage text={item.text} inverted={item.author === 'user'} />
              </div>
            ) : (
              <div className={styles.msgRow__text}>
                <span className={styles.msgRow__waiting}>{t('workspace.waiting')}</span>
              </div>
            )}
          </MessageRow>
        )
      })}
    </Flex>
  )
}
