import { Button } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceApproval } from '@/entities/agent-event/model/types'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import styles from './ApprovalGate.module.css'

function commandPreview(summary: string): string {
  const escaped = summary
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/(--[\w-]+)/g, '<span class="tj-json-flag">$1</span>')
    .replace(/(#.*)$/gm, '<span class="tj-json-comment">$1</span>')

  return `<span class="tj-json-comment"># human-gated action · classification: mutation · fail closed</span>\n${escaped}`
}

export function ApprovalGate({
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
  const statusKind = terminal ? (status === 'approved' ? 'success' : 'error') : 'warning'
  const statusLabel = terminal
    ? status === 'approved'
      ? t('approvals.approvedLabel')
      : t('approvals.rejectedLabel')
    : t('approvals.holdLabel')
  const borderClass = terminal
    ? status === 'approved'
      ? styles['approvalGate--approved']
      : styles['approvalGate--rejected']
    : styles['approvalGate--pending']

  return (
    <section
      className={`${styles.approvalGate} ${borderClass}`}
      aria-label={t('approvals.required')}
      data-testid="approval-gate"
    >
      <div className={styles.approvalGate__head}>
        <StatusBadge kind={statusKind}>{statusLabel}</StatusBadge>
        {!terminal && (
          <span className={styles.approvalGate__hint}>{t('approvals.mutatingAction')}</span>
        )}
      </div>
      <div className={styles.approvalGate__body}>
        <h3 className={styles.approvalGate__summary}>{approval.summary}</h3>
        <div className={styles.approvalGate__preview}>
          <pre dangerouslySetInnerHTML={{ __html: commandPreview(approval.summary) }} />
        </div>
        {failed && <p className={styles.approvalGate__error}>{t('approvals.decisionFailed')}</p>}
        {!terminal && (
          <div className={styles.approvalGate__actions}>
            <Button
              type="primary"
              disabled={disabled || submitting}
              loading={submitting}
              onClick={() => void decide(true)}
            >
              {t('approvals.approve')}
            </Button>
            <Button danger disabled={disabled || submitting} onClick={() => void decide(false)}>
              {t('approvals.reject')}
            </Button>
            <span className={styles.approvalGate__note}>{t('approvals.recordedHint')}</span>
          </div>
        )}
        {terminal && (
          <div className={styles.approvalGate__decided}>
            {status === 'approved' ? t('approvals.approvedNote') : t('approvals.rejectedNote')}
          </div>
        )}
      </div>
    </section>
  )
}
