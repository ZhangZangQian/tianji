import { Badge, Button, Card, Descriptions, Drawer, Empty, Flex, List, Typography } from 'antd'
import type { TFunction } from 'i18next'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { semanticTokens } from '@/app/theme/tokens'
import type {
  WorkspaceActivity,
  WorkspaceOperation,
  WorkspaceStatus,
  WorkspaceTimelineItem,
} from '@/entities/agent-event/model/types'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

import { formatStatus } from './status'

type RailState = {
  status: WorkspaceStatus
  timeline: WorkspaceTimelineItem[]
  evidence: string[]
  activities: WorkspaceActivity[]
  operation?: WorkspaceOperation | null
  budget?: Record<string, unknown> | null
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
    <aside aria-label={t('workspace.runDetails')} style={{ width: semanticTokens.layout.contextRailWidth, flex: '0 0 auto' }}>
      {content}
    </aside>
  )
}

function RailContent({ state }: { state: RailState }) {
  const { t } = useTranslation()
  const pendingCount = state.timeline.filter(
    (item) => item.kind === 'approval' && item.status === 'pending',
  ).length
  return (
    <Flex vertical gap={12}>
      <Card size="small" title={t('workspace.runStatus')}>
        <Badge status={state.status === 'failed' ? 'error' : state.status === 'completed' ? 'success' : 'processing'} />{' '}
        <Typography.Text>{formatStatus(state.status, t)}</Typography.Text>
      </Card>
      <Card size="small" title={t('workspace.phaseTimeline')}>
        {state.activities.length ? (
          <ol aria-label={t('workspace.runActivity')} style={{ margin: 0, paddingInlineStart: 20 }}>
            {state.activities.map((activity) => (
              <li key={activity.id}>
                <Typography.Text strong>{toTitle(activity.label)}</Typography.Text>
                {activity.detail ? <Typography.Paragraph>{activity.detail}</Typography.Paragraph> : null}
              </li>
            ))}
          </ol>
        ) : (
          <Typography.Text type="secondary">{t('workspace.waitingForActivity')}</Typography.Text>
        )}
      </Card>
      <Card size="small" title={t('workspace.budgetElapsed')}>
        <Descriptions column={1} size="small">
          <Descriptions.Item label={t('workspace.usage')}>{formatBudget(state.budget, t)}</Descriptions.Item>
          <Descriptions.Item label={t('workspace.elapsed')}>{formatElapsed(state.budget, t)}</Descriptions.Item>
        </Descriptions>
      </Card>
      <Card size="small" title={t('workspace.evidence')}>
        {state.evidence.length ? (
          <List dataSource={state.evidence} renderItem={(uri) => <List.Item><EvidenceLink uri={uri} /></List.Item>} />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('workspace.noEvidence')} />
        )}
      </Card>
      <Card size="small" title={t('workspace.approvals')}>
        <Typography.Text>{t('workspace.pendingCount', { n: pendingCount })}</Typography.Text>
      </Card>
      <Card size="small" title={t('workspace.operationOutcome')}>
        {state.operation ? (
          <Descriptions column={1} size="small">
            <Descriptions.Item label={t('workspace.tool')}>{state.operation.tool_name}</Descriptions.Item>
            <Descriptions.Item label={t('workspace.status')}>{state.operation.status}</Descriptions.Item>
            <Descriptions.Item label={t('workspace.outcome')}>{state.operation.outcome ?? t('workspace.pending')}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">{t('workspace.noOperation')}</Typography.Text>
        )}
      </Card>
    </Flex>
  )
}

function toTitle(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function formatBudget(budget: Record<string, unknown> | null | undefined, t: TFunction): string {
  const modelTurns = readFiniteNumber(budget?.model_turns)
  return modelTurns === null
    ? t('workspace.notReported')
    : t('workspace.modelTurns', { count: modelTurns, n: modelTurns })
}

function formatElapsed(budget: Record<string, unknown> | null | undefined, t: TFunction): string {
  const elapsed = readFiniteNumber(budget?.elapsed_seconds)
  return elapsed === null ? t('workspace.notReported') : t('workspace.elapsedSeconds', { n: elapsed })
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}
