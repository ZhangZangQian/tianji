import { Empty, Typography } from 'antd'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

export function MilestoneEmptyState({ title, description }: { title: string; description: string }) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="page-title">
      <Typography.Title id="page-title" level={2}>
        {title}
      </Typography.Title>
      <Empty
        description={
          <span>
            {description} {t('common.milestoneLater')}{' '}
            <Link to="/workspace">{t('common.returnToWorkspace')}</Link>.
          </span>
        }
      />
    </section>
  )
}
