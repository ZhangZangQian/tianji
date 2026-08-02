import { Empty, Typography } from 'antd'
import { Link } from 'react-router'

export function MilestoneEmptyState({ title, description }: { title: string; description: string }) {
  return (
    <section aria-labelledby="page-title">
      <Typography.Title id="page-title" level={2}>
        {title}
      </Typography.Title>
      <Empty
        description={
          <span>
            {description} This capability is available in a later milestone.{' '}
            <Link to="/workspace">Return to workspace</Link>.
          </span>
        }
      />
    </section>
  )
}
