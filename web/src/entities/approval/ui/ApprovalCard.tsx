import { Alert, Button, Card, Space, Tag, Typography } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceApproval } from '@/entities/agent-event/model/types'

export function ApprovalCard({
  approval,
  disabled = false,
  onDecision,
}: {
  approval: WorkspaceApproval
  disabled?: boolean
  onDecision(id: string, approved: boolean): Promise<void>
}) {
  const { t } = useTranslation()
  const [submitting, setSubmitting] = useState(false)
  const [status, setStatus] = useState(approval.status)
  const [failed, setFailed] = useState(false)
  const decide = async (approved: boolean) => {
    setSubmitting(true)
    setFailed(false)
    try {
      await onDecision(approval.id, approved)
      setStatus(approved ? 'approved' : 'rejected')
    } catch {
      setFailed(true)
    } finally {
      setSubmitting(false)
    }
  }
  const terminal = status !== 'pending'
  return (
    <Card size="small" title={t('approvals.required')} extra={<Tag>{status}</Tag>}>
      <Typography.Paragraph>{approval.summary}</Typography.Paragraph>
      {failed && <Alert type="error" showIcon title={t('approvals.decisionFailed')} />}
      <Space style={{ marginTop: 12 }}>
        <Button type="primary" disabled={disabled || terminal} loading={submitting} onClick={() => void decide(true)}>
          {t('approvals.approve')}
        </Button>
        <Button danger disabled={disabled || terminal || submitting} onClick={() => void decide(false)}>
          {t('approvals.reject')}
        </Button>
      </Space>
    </Card>
  )
}
