import { useTranslation } from 'react-i18next'

import { MilestoneEmptyState } from '@/shared/ui/MilestoneEmptyState'

export function OperationsPage() {
  const { t } = useTranslation()
  return <MilestoneEmptyState title={t('pages.operations.title')} description={t('pages.operations.description')} />
}
