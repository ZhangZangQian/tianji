import { Button, Drawer } from 'antd'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { layoutTokens, spacingTokens } from '@/app/theme/tokens'
import type {
  WorkspaceActivity,
  WorkspaceOperation,
  WorkspaceStatus,
  WorkspaceTimelineItem,
} from '@/entities/agent-event/model/types'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'
import { KeyValueList } from '@/shared/ui/KeyValueList'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import { formatStatus, toneForStatus } from './run-state'
import styles from './RunContextRail.module.css'

type RailState = {
  status: WorkspaceStatus
  timeline: WorkspaceTimelineItem[]
  evidence: string[]
  activities: WorkspaceActivity[]
  operation?: WorkspaceOperation | null
  budget?: Record<string, unknown> | null
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function toTitle(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className={styles.rail__section}>
      <h4 className={styles.rail__sectionTitle}>{title}</h4>
      {children}
    </section>
  )
}

function RailContent({ state }: { state: RailState }) {
  const { t } = useTranslation()
  const pendingCount = state.timeline.filter(
    (item) => item.kind === 'approval' && item.status === 'pending',
  ).length
  const tone = toneForStatus(state.status)
  const elapsed = readFiniteNumber(state.budget?.elapsed_seconds)
  const modelTurns = readFiniteNumber(state.budget?.model_turns)

  return (
    <div className={styles.rail}>
      <Section title={t('workspace.runStatus')}>
        <StatusBadge kind={tone}>{formatStatus(state.status, t)}</StatusBadge>
      </Section>

      <Section title={t('workspace.budgetElapsed')}>
        <KeyValueList
          items={[
            {
              key: 'turns',
              label:
                modelTurns === null
                  ? t('workspace.notReported')
                  : t('workspace.modelTurns', { count: modelTurns, n: modelTurns }),
              value: modelTurns === null ? '—' : String(modelTurns),
              mono: true,
            },
            {
              key: 'elapsed',
              label:
                elapsed === null ? t('workspace.notReported') : t('workspace.elapsedSeconds', { n: elapsed }),
              value: elapsed === null ? '—' : `${elapsed}s`,
              mono: true,
            },
          ]}
        />
      </Section>

      <Section title={t('workspace.phaseTimeline')}>
        {state.activities.length ? (
          <ul className={styles.rail__activityList}>
            {state.activities.map((activity) => (
              <li key={activity.id} className={styles.rail__activityItem}>
                <span className={styles.rail__activityDot} aria-hidden="true" />
                <span>
                  <strong>{toTitle(activity.label)}</strong>
                  {activity.detail ? ` ${activity.detail}` : null}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <span className={styles.rail__empty}>{t('workspace.waitingForActivity')}</span>
        )}
      </Section>

      <Section title={t('workspace.approvals')}>
        <StatusBadge kind={pendingCount > 0 ? 'warning' : 'neutral'}>
          {t('workspace.pendingCount', { n: pendingCount })}
        </StatusBadge>
      </Section>

      <Section title={t('workspace.evidence')}>
        {state.evidence.length ? (
          <ul className={styles.rail__evidenceList}>
            {state.evidence.map((uri) => (
              <li key={uri}>
                <EvidenceLink uri={uri} />
              </li>
            ))}
          </ul>
        ) : (
          <span className={styles.rail__empty}>{t('workspace.noEvidence')}</span>
        )}
      </Section>

      <Section title={t('workspace.operationOutcome')}>
        <KeyValueList
          items={[
            { key: 'tool', label: t('workspace.tool'), value: state.operation?.tool_name ?? '—', mono: true },
            { key: 'status', label: t('workspace.status'), value: state.operation?.status ?? '—' },
            { key: 'outcome', label: t('workspace.outcome'), value: state.operation?.outcome ?? '—' },
          ]}
        />
      </Section>
    </div>
  )
}

export function RunContextRail({ state, compact }: { state: RailState; compact: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const content = <RailContent state={state} />

  if (compact) {
    return (
      <>
        <Button onClick={() => setOpen(true)}>{t('workspace.runDetails')}</Button>
        <Drawer
          title={t('workspace.runDetails')}
          open={open}
          onClose={() => setOpen(false)}
          size={layoutTokens.contextRailWidth + spacingTokens.space20}
        >
          {content}
        </Drawer>
      </>
    )
  }

  return (
    <aside aria-label={t('workspace.runDetails')} className={styles.rail__aside}>
      {content}
    </aside>
  )
}
