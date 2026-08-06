import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { EmptyState } from './EmptyState'
import { PageHeader } from './PageHeader'

export function MilestoneEmptyState({ title, description }: { title: string; description: string }) {
  const { t } = useTranslation()
  return (
    <section aria-label={title}>
      <PageHeader title={title} />
      <EmptyState
        title={title}
        description={`${description} ${t('common.milestoneLater')}`}
        action={
          <>
            <Link to="/workspace">{t('common.returnToWorkspace')}</Link>.
          </>
        }
      />
    </section>
  )
}
