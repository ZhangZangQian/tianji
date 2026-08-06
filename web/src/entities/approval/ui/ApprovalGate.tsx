import { Button } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceApproval } from '@/entities/agent-event/model/types'

function commandPreview(summary: string): string {
  const escaped = summary
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/(--[\w-]+)/g, '<span class="tj-k">$1</span>')
    .replace(/(#.*)$/gm, '<span class="tj-s">$1</span>')
  return `<span class="tj-dim"># human-gated action · classification: mutation · fail closed</span>\n${escaped}`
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
  return (
    <section
      className={`tj-gate${terminal ? (status === 'approved' ? ' tj-gate--ok' : ' tj-gate--rej') : ''}${terminal ? ' tj-gate--decided' : ''}`}
      aria-label={t('approvals.required')}
    >
      <div className="tj-gate__tape">
        <span className="tj-gate__glyph" aria-hidden="true">
          {terminal ? (status === 'approved' ? '✓' : '✕') : '⏸'}
        </span>
        <span className="tj-gate__gt">
          {terminal
            ? status === 'approved'
              ? t('approvals.approvedLabel')
              : t('approvals.rejectedLabel')
            : t('approvals.holdLabel')}
        </span>
        {!terminal && <span className="tj-gate__ghint">{t('approvals.mutatingAction')}</span>}
      </div>
      <div className="tj-gate__body">
        <h3>{approval.summary}</h3>
        <div
          className="tj-well"
          style={{ background: 'var(--tianji-cmd-bg)', color: 'var(--tianji-cmd-fg)' }}
        >
          <pre
            style={{ color: 'var(--tianji-cmd-fg)' }}
            dangerouslySetInnerHTML={{ __html: commandPreview(approval.summary) }}
          />
        </div>
        {failed && (
          <p style={{ color: 'var(--tianji-bad)', fontSize: 12.5, margin: '8px 0 0' }}>
            {t('approvals.decisionFailed')}
          </p>
        )}
        <div className="tj-gate__acts">
          <Button
            type="primary"
            danger={false}
            disabled={disabled || terminal}
            loading={submitting}
            onClick={() => void decide(true)}
            style={{ background: 'var(--tianji-guard)', borderColor: 'var(--tianji-guard)', color: 'var(--tianji-on-guard)', fontWeight: 600 }}
          >
            {t('approvals.approve')}
          </Button>
          <Button danger disabled={disabled || terminal || submitting} onClick={() => void decide(false)}>
            {t('approvals.reject')}
          </Button>
          <span className="tj-gate__note">{t('approvals.recordedHint')}</span>
        </div>
        <div className="tj-gate__decided">
          {status === 'approved' ? t('approvals.approvedNote') : t('approvals.rejectedNote')}
        </div>
      </div>
    </section>
  )
}
