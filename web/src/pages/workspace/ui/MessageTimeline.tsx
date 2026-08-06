import { Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import { ApprovalGate } from '@/entities/approval/ui/ApprovalGate'
import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'
import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { OperationSlip } from '@/pages/workspace/ui/OperationSlip'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

/** The Big Dipper asterism — the third star (Tianji) glows amber. */
function TianjiMark({ size = 34 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 30 30" fill="none" aria-hidden="true">
      <g stroke="currentColor" strokeWidth="1.6">
        <line x1="4" y1="22" x2="9" y2="15" />
        <line x1="9" y1="15" x2="14" y2="17" />
        <line x1="14" y1="17" x2="17" y2="12" />
        <line x1="17" y1="12" x2="22" y2="13" />
        <line x1="22" y1="13" x2="25" y2="7" />
      </g>
      <circle cx="14" cy="17" r="2.4" fill="currentColor" />
    </svg>
  )
}

/** Invitation state: what to ask, and the governed-action promise. */
export function EmptyPrompt({ onSuggestion }: { onSuggestion(text: string): void }) {
  const { t } = useTranslation()
  return (
    <section className="tj-empty">
      <div className="tj-empty__mark">
        <TianjiMark />
      </div>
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
  return (
    <article className={`tj-ev tj-ev--${author}`} aria-label={`${author === 'user' ? t('workspace.you') : t('workspace.agent')} message`}>
      <span className="tj-ev__av" aria-hidden="true">
        {author === 'user' ? 'U' : (
          <svg width="14" height="14" viewBox="0 0 30 30" fill="none">
            <g stroke="currentColor" strokeWidth="2">
              <line x1="4" y1="22" x2="9" y2="15" />
              <line x1="9" y1="15" x2="14" y2="17" />
              <line x1="14" y1="17" x2="17" y2="12" />
              <line x1="17" y1="12" x2="22" y2="13" />
              <line x1="22" y1="13" x2="25" y2="7" />
            </g>
            <circle cx="14" cy="17" r="2.4" fill="currentColor" />
          </svg>
        )}
      </span>
      <div className="tj-ev__body">
        <span className="tj-ev__meta">
          <span>{author === 'user' ? t('workspace.you') : t('workspace.agent')}</span>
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
    <Flex vertical gap={12} aria-live="polite">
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
          </MessageRow>
        )
      })}
    </Flex>
  )
}
