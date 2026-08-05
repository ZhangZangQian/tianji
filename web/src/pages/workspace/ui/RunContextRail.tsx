import { Badge, Button, Card, Descriptions, Drawer, Empty, Flex, List, Typography } from 'antd'
import { useState } from 'react'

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
  const [open, setOpen] = useState(false)
  const content = <RailContent state={state} />
  if (compact) {
    return (
      <>
        <Button onClick={() => setOpen(true)}>Run details</Button>
        <Drawer title="Run details" open={open} onClose={() => setOpen(false)} size={360}>
          {content}
        </Drawer>
      </>
    )
  }
  return (
    <aside aria-label="Run details" style={{ width: semanticTokens.layout.contextRailWidth, flex: '0 0 auto' }}>
      {content}
    </aside>
  )
}

function RailContent({ state }: { state: RailState }) {
  return (
    <Flex vertical gap={12}>
      <Card size="small" title="Run status">
        <Badge status={state.status === 'failed' ? 'error' : state.status === 'completed' ? 'success' : 'processing'} />{' '}
        <Typography.Text>{formatStatus(state.status)}</Typography.Text>
      </Card>
      <Card size="small" title="Phase timeline">
        {state.activities.length ? (
          <ol aria-label="Run activity" style={{ margin: 0, paddingInlineStart: 20 }}>
            {state.activities.map((activity) => (
              <li key={activity.id}>
                <Typography.Text strong>{toTitle(activity.label)}</Typography.Text>
                {activity.detail ? <Typography.Paragraph>{activity.detail}</Typography.Paragraph> : null}
              </li>
            ))}
          </ol>
        ) : (
          <Typography.Text type="secondary">Waiting for Run activity.</Typography.Text>
        )}
      </Card>
      <Card size="small" title="Budget and elapsed">
        <Descriptions column={1} size="small">
          <Descriptions.Item label="Usage">{formatBudget(state.budget)}</Descriptions.Item>
          <Descriptions.Item label="Elapsed">{formatElapsed(state.budget)}</Descriptions.Item>
        </Descriptions>
      </Card>
      <Card size="small" title="Evidence">
        {state.evidence.length ? (
          <List dataSource={state.evidence} renderItem={(uri) => <List.Item><EvidenceLink uri={uri} /></List.Item>} />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No evidence yet" />
        )}
      </Card>
      <Card size="small" title="Approvals">
        <Typography.Text>
          {state.timeline.filter((item) => item.kind === 'approval' && item.status === 'pending').length} pending
        </Typography.Text>
      </Card>
      <Card size="small" title="Operation outcome">
        {state.operation ? (
          <Descriptions column={1} size="small">
            <Descriptions.Item label="Tool">{state.operation.tool_name}</Descriptions.Item>
            <Descriptions.Item label="Status">{state.operation.status}</Descriptions.Item>
            <Descriptions.Item label="Outcome">{state.operation.outcome ?? 'Pending'}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">No Operation created.</Typography.Text>
        )}
      </Card>
    </Flex>
  )
}

function toTitle(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function formatBudget(budget: Record<string, unknown> | null | undefined): string {
  const modelTurns = readFiniteNumber(budget?.model_turns)
  return modelTurns === null ? 'Not reported' : `${modelTurns} model turn${modelTurns === 1 ? '' : 's'}`
}

function formatElapsed(budget: Record<string, unknown> | null | undefined): string {
  const elapsed = readFiniteNumber(budget?.elapsed_seconds)
  return elapsed === null ? 'Not reported' : `${elapsed}s elapsed`
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}
