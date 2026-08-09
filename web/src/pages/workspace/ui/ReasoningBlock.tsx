import { BulbOutlined } from '@ant-design/icons'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceReasoning } from '@/entities/agent-event/model/types'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

import { TimelineEvidence } from './TimelineEvidence'

export function ReasoningBlock({
  reasoning,
  active,
}: {
  reasoning: WorkspaceReasoning
  active: boolean
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(active)
  const [previousActive, setPreviousActive] = useState(active)

  if (previousActive !== active) {
    setPreviousActive(active)
    if (previousActive && !active) setOpen(false)
  }

  return (
    <details
      className="tj-reasoning"
      data-timeline-kind="reasoning"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        <BulbOutlined aria-hidden="true" />
        <span>{t('workspace.thinking')}</span>
      </summary>
      <div className="tj-reasoning__content">
        <MarkdownMessage text={reasoning.text} />
        <TimelineEvidence evidence={reasoning.evidence} />
      </div>
    </details>
  )
}
