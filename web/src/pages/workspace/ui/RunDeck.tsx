import { Button } from 'antd'
import { useTranslation } from 'react-i18next'

import type { ConversationScope } from '@/entities/conversation/api/conversations'
import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import { RUN_PHASES, formatStatus, phaseStateFor, toneForStatus } from './run-state'
import styles from './RunDeck.module.css'

function Segment({
  phase,
  state,
}: {
  phase: (typeof RUN_PHASES)[number]
  state: 'done' | 'now' | 'todo'
}) {
  const { t } = useTranslation()
  return (
    <div
      className={`${styles.runDeck__segment} ${styles[`runDeck__segment--${state}`]}`}
      role="listitem"
    >
      <span className={styles.runDeck__segmentNode} aria-hidden="true">
        {state === 'done' && (
          <svg className={styles.runDeck__segmentCheck} viewBox="0 0 10 10" fill="none">
            <path d="M2 5.4l2.1 2L8 3.4" stroke="currentColor" strokeWidth="1.6" />
          </svg>
        )}
      </span>
      <span className={styles.runDeck__segmentLabel}>{t(phase.labelKey)}</span>
    </div>
  )
}

export function RunDeck({
  status,
  scope,
  onNewSession,
}: {
  status: WorkspaceStatus
  scope: ConversationScope
  onNewSession(): void
}) {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { states, done } = phaseStateFor(status)
  const tone = toneForStatus(status)
  const disabled = !authenticated

  return (
    <div className={styles.runDeck}>
      <div className={styles.runDeck__header}>
        <StatusBadge kind={tone}>{formatStatus(status, t)}</StatusBadge>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.environmentLabel')}</span>
          {scope.environment ?? t('workspace.notSelected')}
        </span>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.clustersLabel')}</span>
          {scope.cluster_ids.length ? scope.cluster_ids.join(', ') : t('workspace.allPermitted')}
        </span>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.namespacesLabel')}</span>
          {scope.namespaces.length ? scope.namespaces.join(', ') : t('workspace.allPermitted')}
        </span>
        <span className={styles.runDeck__spacer} />
        <Button onClick={onNewSession} disabled={disabled} size="small">
          {t('workspace.newSession')}
        </Button>
      </div>
      <div
        className={`${styles.runDeck__track} ${done ? styles['runDeck__track--done'] : ''}`}
        role="list"
        aria-label={t('workspace.phaseTimeline')}
      >
        {RUN_PHASES.map((phase) => (
          <Segment key={phase.key} phase={phase} state={states[phase.key]} />
        ))}
      </div>
    </div>
  )
}
