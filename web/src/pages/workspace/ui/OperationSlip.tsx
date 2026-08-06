import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceToolCall } from '@/entities/agent-event/model/types'

import styles from './OperationSlip.module.css'

function highlightJson(value: unknown): string {
  const rendered = typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
  const bounded = rendered.length > 8_000 ? `${rendered.slice(0, 8_000)}…` : rendered
  const escaped = bounded.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  // highlight bare JSON keys:  "key": value
  return escaped.replace(/^(\s*)("(?:[^"\\]|\\.)*")(:)/gm, '$1<span class="tj-json-key">$2</span>$3')
}

export function OperationSlip({ toolCall }: { toolCall: WorkspaceToolCall }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const hasDetails =
    toolCall.arguments !== undefined ||
    (toolCall.status === 'completed' && toolCall.result !== undefined)
  return (
    <article
      className={`${styles.opSlip} ${open ? styles['opSlip--open'] : ''}`}
      data-testid="operation-slip"
    >
      <div
        className={`${styles.opSlip__head} ${hasDetails ? styles['opSlip__head--interactive'] : ''}`}
        role={hasDetails ? 'button' : undefined}
        tabIndex={hasDetails ? 0 : undefined}
        aria-expanded={hasDetails ? open : undefined}
        onClick={() => {
          if (hasDetails) {
            setOpen((value) => !value)
          }
        }}
        onKeyDown={(event) => {
          if (hasDetails && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault()
            setOpen((value) => !value)
          }
        }}
      >
        <span className={styles.opSlip__rail} aria-hidden="true" />
        <span className={styles.opSlip__name}>{toolCall.toolName}</span>
        <span className={styles.opSlip__state}>
          {t(toolCall.status === 'completed' ? 'workspace.completed' : 'workspace.proposed')}
        </span>
        {hasDetails && (
          <span className={styles.opSlip__chev} aria-hidden="true">
            ▶
          </span>
        )}
      </div>
      {open && (
        <div className={styles.opSlip__body}>
          {toolCall.arguments !== undefined && (
            <div className={styles.opSlip__well}>
              <span className={styles.opSlip__wellLabel}>{t('workspace.arguments')}</span>
              <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.arguments) }} />
            </div>
          )}
          {toolCall.status === 'completed' && toolCall.result !== undefined && (
            <div className={styles.opSlip__well}>
              <span className={styles.opSlip__wellLabel}>{t('workspace.result')}</span>
              <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.result) }} />
            </div>
          )}
        </div>
      )}
    </article>
  )
}
