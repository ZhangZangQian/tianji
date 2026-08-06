import { Button, Drawer, Flex } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type {
  WorkspaceActivity,
  WorkspaceOperation,
  WorkspaceStatus,
  WorkspaceTimelineItem,
} from '@/entities/agent-event/model/types'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

import { formatStatus, toneForStatus } from './run-state'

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

/** One small telemetry cell: uppercase label + monospace reading. */
function Cell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="tj-tel">
      <h4 className="tj-tel__h">{title}</h4>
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
  return (
    <Flex vertical gap={12}>
      <Cell title={t('workspace.runStatus')}>
        <Flex align="center" justify="space-between">
          <span className={`tj-stat tj-stat--${tone}`}>{formatStatus(state.status, t)}</span>
          <span className="tj-beam">
            <span className="tj-beam__dot" />
            SSE
          </span>
        </Flex>
      </Cell>
      <Cell title={t('workspace.budgetElapsed')}>
        <Flex gap={16} align="flex-end">
          <div>
            <div className="tj-bignum">{readFiniteNumber(state.budget?.model_turns) ?? '—'}</div>
            <div className="tj-clock__lab">
              {readFiniteNumber(state.budget?.model_turns) === null
                ? t('workspace.notReported')
                : t('workspace.modelTurns', {
                    count: readFiniteNumber(state.budget?.model_turns),
                    n: readFiniteNumber(state.budget?.model_turns),
                  })}
            </div>
          </div>
          <div>
            <div className="tj-clock">{elapsed === null ? '—' : `${elapsed}s`}</div>
            <div className="tj-clock__lab">
              {elapsed === null
                ? t('workspace.notReported')
                : t('workspace.elapsedSeconds', { n: elapsed })}
            </div>
          </div>
        </Flex>
      </Cell>
      <Cell title={t('workspace.phaseTimeline')}>
        {state.activities.length ? (
          <ul className="tj-activity" style={{ margin: 0, padding: 0, listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 5 }}>
            {state.activities.map((activity) => (
              <li key={activity.id} style={{ display: 'flex', gap: 8, alignItems: 'baseline', fontSize: 12, color: 'var(--tianji-ink-2)' }}>
                <span aria-hidden="true" style={{ width: 5, height: 5, borderRadius: '50%', background: 'var(--tianji-signal)', flex: '0 0 5px' }} />
                <span style={{ minWidth: 0 }}>
                  <strong style={{ fontWeight: 600, color: 'var(--tianji-ink)' }}>{toTitle(activity.label)}</strong>
                  {activity.detail ? <span> {activity.detail}</span> : null}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <span style={{ fontSize: 12, color: 'var(--tianji-ink-3)' }}>{t('workspace.waitingForActivity')}</span>
        )}
      </Cell>
      <Cell title={t('workspace.approvals')}>
        <span className="tj-pill">
          <span className="tj-pill__n">{pendingCount}</span> {t('workspace.pendingCount', { n: pendingCount })}
        </span>
      </Cell>
      <Cell title={t('workspace.evidence')}>
        {state.evidence.length ? (
          <div className="tj-evid" style={{ border: 0, background: 'transparent', padding: 0 }}>
            <ul>
              {state.evidence.map((uri) => (
                <li key={uri}>
                  <EvidenceLink uri={uri} />
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <span style={{ fontSize: 12, color: 'var(--tianji-ink-3)' }}>{t('workspace.noEvidence')}</span>
        )}
      </Cell>
      <Cell title={t('workspace.operationOutcome')}>
        <dl className="tj-kv" style={{ margin: 0 }}>
          <dt>{t('workspace.tool')}</dt>
          <dd>{state.operation?.tool_name ?? '—'}</dd>
          <dt>{t('workspace.status')}</dt>
          <dd>{state.operation?.status ?? '—'}</dd>
          <dt>{t('workspace.outcome')}</dt>
          <dd>{state.operation?.outcome ?? '—'}</dd>
        </dl>
      </Cell>
    </Flex>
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
        <Drawer title={t('workspace.runDetails')} open={open} onClose={() => setOpen(false)} size={360}>
          {content}
        </Drawer>
      </>
    )
  }
  return (
    <aside
      aria-label={t('workspace.runDetails')}
      style={{
        width: 'var(--tianji-rail-w)',
        flex: '0 0 auto',
        borderLeft: '1px solid var(--tianji-hair)',
        background: 'var(--tianji-panel)',
        padding: '16px 16px 20px',
      }}
    >
      {content}
    </aside>
  )
}
