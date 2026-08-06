import { Button, Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import type { ConversationScope } from '@/entities/conversation/api/conversations'
import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

import { RUN_PHASES, formatStatus, phaseStateFor, toneForStatus } from './run-state'

function Segment({ phase, state }: { phase: (typeof RUN_PHASES)[number]; state: 'done' | 'now' | 'todo' }) {
  const { t } = useTranslation()
  return (
    <div className={`tj-seg tj-seg--${state}`}>
      <span className="tj-seg__node" aria-hidden="true">
        <svg viewBox="0 0 10 10" fill="none" width="9" height="9">
          <path d="M2 5.4l2.1 2L8 3.4" stroke="#fff" strokeWidth="1.6" />
        </svg>
      </span>
      <span className="tj-seg__lab">{t(phase.labelKey)}</span>
      {phase.extra && <span className="tj-seg__sub">{phase.extra}</span>}
    </div>
  )
}

/**
 * The run deck: run id, scope chips, status pill, and the trace tape — the
 * signature element that walks the run's lifecycle phase by phase.
 */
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
    <div className="tj-rundeck" style={{ background: 'var(--tianji-panel)', border: '1px solid var(--tianji-hair)', borderRadius: 'var(--tianji-r-lg)', padding: '14px 16px 16px' }}>
      <Flex align="center" gap={10} wrap style={{ paddingBottom: 12, borderBottom: '1px solid var(--tianji-hair)' }}>
        <span className="tj-runid">
          RUN <b>—</b>
        </span>
        <span className={`tj-stat tj-stat--${tone}`}>{formatStatus(status, t)}</span>
        <span className="tj-chip">
          <span className="tj-chip__k">{t('workspace.environmentLabel')}</span> {scope.environment ?? t('workspace.notSelected')}
        </span>
        <span className="tj-chip">
          <span className="tj-chip__k">{t('workspace.clustersLabel')}</span>{' '}
          {scope.cluster_ids.length ? scope.cluster_ids.join(', ') : t('workspace.allPermitted')}
        </span>
        <span className="tj-chip">
          <span className="tj-chip__k">{t('workspace.namespacesLabel')}</span>{' '}
          {scope.namespaces.length ? scope.namespaces.join(', ') : t('workspace.allPermitted')}
        </span>
        <div style={{ flex: 1 }} />
        <Button onClick={onNewSession} disabled={disabled}>
          {t('workspace.newSession')}
        </Button>
      </Flex>
      <div className={`tj-trace${done ? ' tj-trace--done' : ''}`} style={{ marginTop: 14 }}>
        <Flex className="tj-trace__tl" style={{ position: 'relative' }}>
          {RUN_PHASES.map((phase) => (
            <Segment key={phase.key} phase={phase} state={states[phase.key]} />
          ))}
        </Flex>
      </div>
    </div>
  )
}
