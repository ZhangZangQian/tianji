import { Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import type { WorkspaceStatus, WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

import { ReasoningBlock } from './ReasoningBlock'
import { TimelineEvidence } from './TimelineEvidence'
import { ToolCallCard } from './ToolCallCard'

type MessageItem = Extract<WorkspaceTimelineItem, { kind: 'message' }>
type VisibleTimelineItem = Exclude<WorkspaceTimelineItem, { kind: 'approval' }>
type TimelineTurn =
  | { kind: 'user'; key: string; item: MessageItem }
  | { kind: 'agent'; key: string; items: VisibleTimelineItem[] }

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
  timelineKind = 'message',
}: {
  author: 'user' | 'agent'
  children: React.ReactNode
  timestamp?: string
  timelineKind?: 'message' | null
}) {
  const { t } = useTranslation()
  const authorLabel = author === 'user' ? t('workspace.you') : t('workspace.agent')
  return (
    <article
      className={`tj-ev tj-ev--${author}`}
      aria-label={`${authorLabel} message`}
      {...(timelineKind ? { 'data-timeline-kind': timelineKind } : {})}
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

function MessageContent({ item, timelineKind = false }: { item: MessageItem; timelineKind?: boolean }) {
  const { t } = useTranslation()
  return (
    <div {...(timelineKind ? { 'data-timeline-kind': 'message' } : {})}>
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
    </div>
  )
}

function groupTimelineIntoTurns(items: WorkspaceTimelineItem[]): TimelineTurn[] {
  const turns: TimelineTurn[] = []
  let agentTurn: Extract<TimelineTurn, { kind: 'agent' }> | null = null

  for (const item of items) {
    if (item.kind === 'approval') continue
    if (item.kind === 'message' && item.author === 'user') {
      turns.push({ kind: 'user', key: item.id, item })
      agentTurn = null
      continue
    }
    if (!agentTurn) {
      const key =
        item.kind === 'message'
          ? item.id
          : item.kind === 'reasoning'
            ? item.id
            : `${item.callId}-${item.position}`
      agentTurn = { kind: 'agent', key: `agent-turn-${key}`, items: [] }
      turns.push(agentTurn)
    }
    agentTurn.items.push(item)
  }

  return turns
}

const ACTIVE_REASONING_STATUSES = new Set<WorkspaceStatus>(['streaming', 'reconnecting'])

function findActiveReasoning(
  items: WorkspaceTimelineItem[],
  status: WorkspaceStatus,
): WorkspaceTimelineItem | null {
  if (!ACTIVE_REASONING_STATUSES.has(status)) return null
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    if (item.kind === 'message' && item.author === 'agent' && item.text.length === 0) continue
    return item.kind === 'reasoning' ? item : null
  }
  return null
}

export function MessageTimeline({
  items,
  status,
  onSuggestion,
}: {
  items: WorkspaceTimelineItem[]
  status: WorkspaceStatus
  approvalsDisabled?: boolean
  onApprovalDecision?(id: string, approved: boolean): Promise<void>
  onSuggestion?(text: string): void
}) {
  const activeReasoning = findActiveReasoning(items, status)
  const turns = groupTimelineIntoTurns(items)
  if (turns.length === 0) {
    return (
      <div aria-live="polite">
        <EmptyPrompt onSuggestion={onSuggestion ?? (() => undefined)} />
      </div>
    )
  }
  return (
    <Flex vertical gap={6} aria-live="polite">
      {turns.map((turn) => {
        if (turn.kind === 'user') {
          return (
            <MessageRow key={turn.key} author="user">
              <MessageContent item={turn.item} />
            </MessageRow>
          )
        }
        return (
          <MessageRow key={turn.key} author="agent" timelineKind={null}>
            <div className="tj-agent-turn__items">
              {turn.items.map((item) => {
                if (item.kind === 'reasoning') {
                  return (
                    <ReasoningBlock
                      key={item.id}
                      reasoning={item}
                      active={item === activeReasoning}
                    />
                  )
                }
                if (item.kind === 'tool-call') {
                  return <ToolCallCard key={`${item.callId}-${item.position}`} tool={item} />
                }
                return <MessageContent key={item.id} item={item} timelineKind />
              })}
            </div>
          </MessageRow>
        )
      })}
    </Flex>
  )
}
