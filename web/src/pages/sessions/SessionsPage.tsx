import { useTranslation } from 'react-i18next'

import { MilestoneEmptyState } from '@/shared/ui/MilestoneEmptyState'

export function SessionsPage() {
  const { t } = useTranslation()
  return <MilestoneEmptyState title={t('pages.sessions.title')} description={t('pages.sessions.description')} />
}
