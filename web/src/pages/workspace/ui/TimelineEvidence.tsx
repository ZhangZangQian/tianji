import { useTranslation } from 'react-i18next'

import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'

export function TimelineEvidence({ evidence }: { evidence: string[] }) {
  const { t } = useTranslation()
  if (evidence.length === 0) return null

  return (
    <ul className="tj-inline-evidence" aria-label={t('workspace.evidence')}>
      {evidence.map((uri) => (
        <li key={uri}>
          <EvidenceLink uri={uri} />
        </li>
      ))}
    </ul>
  )
}
