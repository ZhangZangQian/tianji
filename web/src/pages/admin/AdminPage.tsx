import { Result, Space, Typography } from 'antd'

import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function AdminPage() {
  const token = useAuthStore((state) => state.token)
  if (!token) {
    return (
      <Result
        status="403"
        title={<Typography.Title level={2}>Administrator access required</Typography.Title>}
        subTitle="Provide a bearer token and the server will enforce the administrator role."
      />
    )
  }
  return (
    <section aria-labelledby="admin-title">
      <Typography.Title id="admin-title" level={2}>
        Administration
      </Typography.Title>
      <Typography.Paragraph>
        Read-only catalogs are served by the administrator-authorized API boundary.
      </Typography.Paragraph>
      <Space orientation="vertical">
        <a href="/v1/admin/clusters">Cluster catalog</a>
        <a href="/v1/admin/models">Model catalog</a>
        <a href="/v1/admin/skills">Skill catalog</a>
      </Space>
    </section>
  )
}
