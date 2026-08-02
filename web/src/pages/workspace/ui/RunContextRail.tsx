import { Badge, Button, Card, Descriptions, Drawer, Empty, Flex, List, Typography } from 'antd'
import { useState } from 'react'

import { semanticTokens } from '@/app/theme/tokens'
import type { WorkspaceApproval, WorkspaceOperation, WorkspaceStatus } from '@/entities/agent-event/model/types'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

import { formatStatus } from './status'

type RailState = {
  status: WorkspaceStatus
  evidence: string[]
  approvals: WorkspaceApproval[]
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
      <Card size="small" title="Evidence">
        {state.evidence.length ? (
          <List dataSource={state.evidence} renderItem={(uri) => <List.Item><EvidenceLink uri={uri} /></List.Item>} />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No evidence yet" />
        )}
      </Card>
      <Card size="small" title="Approvals">
        <Typography.Text>{state.approvals.filter((item) => item.status === 'pending').length} pending</Typography.Text>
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
