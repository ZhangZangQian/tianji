import { useTranslation } from 'react-i18next'

import { MilestoneEmptyState } from '@/shared/ui/MilestoneEmptyState'

export function ApprovalsPage() {
  const { t } = useTranslation()
  return <MilestoneEmptyState title={t('pages.approvals.title')} description={t('pages.approvals.description')} />
}
