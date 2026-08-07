import { LinkOutlined } from '@ant-design/icons'
import { useTranslation } from 'react-i18next'

import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

export function EvidenceStrip({ evidence }: { evidence: string[] }) {
  const { t } = useTranslation()
  if (evidence.length === 0) return null

  return (
    <section className="tj-evidence-strip" aria-label={t('workspace.evidence')}>
      <div className="tj-evidence-strip__label">
        <LinkOutlined aria-hidden="true" />
        {t('workspace.evidence')}
      </div>
      <ul>
        {evidence.map((uri) => (
          <li key={uri}>
            <EvidenceLink uri={uri} />
          </li>
        ))}
      </ul>
    </section>
  )
}
