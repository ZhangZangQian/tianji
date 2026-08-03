import { useQuery } from '@tanstack/react-query'
import { Card, List, Result, Space, Typography } from 'antd'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { apiRequest } from '@/shared/api/api-client'

type ClusterCatalogEntry = { id: string; name: string; external_id?: string; environment_id?: string | null }
type ModelCatalogEntry = { id: string; provider: string; model: string }
type SkillCatalogEntry = { name: string; description: string }

export function AdminPage() {
  const token = useAuthStore((state) => state.token)
  const clusters = useQuery({
    queryKey: ['admin', 'clusters'],
    queryFn: () => apiRequest<ClusterCatalogEntry[]>('/v1/admin/clusters', { token }),
    enabled: Boolean(token),
  })
  const models = useQuery({
    queryKey: ['admin', 'models'],
    queryFn: () => apiRequest<ModelCatalogEntry[]>('/v1/admin/models', { token }),
    enabled: Boolean(token),
  })
  const skills = useQuery({
    queryKey: ['admin', 'skills'],
    queryFn: () => apiRequest<SkillCatalogEntry[]>('/v1/admin/skills', { token }),
    enabled: Boolean(token),
  })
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
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <CatalogCard
          title="Clusters"
          loading={clusters.isLoading}
          entries={clusters.data ?? []}
          render={(entry) => entry.name}
        />
        <CatalogCard
          title="Models"
          loading={models.isLoading}
          entries={models.data ?? []}
          render={(entry) => `${entry.provider} · ${entry.model}`}
        />
        <CatalogCard
          title="Skills"
          loading={skills.isLoading}
          entries={skills.data ?? []}
          render={(entry) => `${entry.name} · ${entry.description}`}
        />
      </Space>
    </section>
  )
}

function CatalogCard<Entry>({
  title,
  loading,
  entries,
  render,
}: {
  title: string
  loading: boolean
  entries: Entry[]
  render(entry: Entry): string
}) {
  return (
    <Card size="small" title={title} loading={loading}>
      <List
        locale={{ emptyText: 'No entries available' }}
        dataSource={entries}
        renderItem={(entry) => <List.Item>{render(entry)}</List.Item>}
      />
    </Card>
  )
}
