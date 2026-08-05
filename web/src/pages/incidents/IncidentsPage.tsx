import { useTranslation } from 'react-i18next'

import { MilestoneEmptyState } from '@/shared/ui/MilestoneEmptyState'

export function IncidentsPage() {
  const { t } = useTranslation()
  return <MilestoneEmptyState title={t('pages.incidents.title')} description={t('pages.incidents.description')} />
}
