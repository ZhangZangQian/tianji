import { ToolOutlined } from '@ant-design/icons'
import { useTranslation } from 'react-i18next'

import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'

import { TimelineEvidence } from './TimelineEvidence'

type ToolCallItem = Extract<WorkspaceTimelineItem, { kind: 'tool-call' }>

const MAX_DETAIL_LENGTH = 6000
const MAX_SUMMARY_LENGTH = 240

function parseJson(value: string): unknown {
  try {
    return JSON.parse(value)
  } catch {
    return value
  }
}

function normalizedValue(value: unknown): unknown {
  return typeof value === 'string' ? parseJson(value) : value
}

function bounded(value: string, limit: number): string {
  return value.length > limit ? `${value.slice(0, limit)}…` : value
}

function formattedValue(value: unknown): string {
  const normalized = normalizedValue(value)
  if (typeof normalized === 'string') return bounded(normalized, MAX_DETAIL_LENGTH)
  try {
    return bounded(JSON.stringify(normalized, null, 2) ?? '', MAX_DETAIL_LENGTH)
  } catch {
    return bounded(String(normalized), MAX_DETAIL_LENGTH)
  }
}

function resultSummary(result: unknown): string | null {
  const normalized = normalizedValue(result)
  if (normalized && typeof normalized === 'object' && !Array.isArray(normalized)) {
    const summary = (normalized as Record<string, unknown>).summary
    if (typeof summary === 'string' && summary) return bounded(summary, MAX_SUMMARY_LENGTH)
  }
  if (typeof normalized === 'string' && normalized) return bounded(normalized, MAX_SUMMARY_LENGTH)
  return null
}

export function ToolCallCard({ tool }: { tool: ToolCallItem }) {
  const { t } = useTranslation()
  const status =
    tool.status === 'completed' ? t('workspace.toolCompleted') : t('workspace.toolRunning')
  const summary = resultSummary(tool.result)

  return (
    <section
      className={`tj-tool-event tj-tool-event--${tool.status}`}
      data-timeline-kind="tool-call"
      aria-label={`${tool.toolName} ${status}`}
    >
      <div className="tj-tool-event__header">
        <ToolOutlined aria-hidden="true" />
        <code>{tool.toolName}</code>
        <span className="tj-tool-event__status">{status}</span>
      </div>
      {summary && <p className="tj-tool-event__summary">{summary}</p>}
      <details className="tj-tool-event__details">
        <summary>{t('workspace.toolDetails')}</summary>
        {tool.arguments !== undefined && (
          <section>
            <h4>{t('workspace.toolArguments')}</h4>
            <pre>{formattedValue(tool.arguments)}</pre>
          </section>
        )}
        {tool.result !== undefined && (
          <section>
            <h4>{t('workspace.toolResult')}</h4>
            <pre>{formattedValue(tool.result)}</pre>
          </section>
        )}
      </details>
      <TimelineEvidence evidence={tool.evidence} />
    </section>
  )
}
