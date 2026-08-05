import { useQuery } from '@tanstack/react-query'
import { Card, List, Result, Space, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { ExecutorConnections } from '@/features/executor-administration/ui/ExecutorConnections'
import { SkillAdministration } from '@/features/skill-administration/ui/SkillAdministration'
import { apiRequest } from '@/shared/api/api-client'

type ClusterCatalogEntry = { id: string; name: string; external_id?: string; environment_id?: string | null }
type ModelCatalogEntry = { id: string; provider: string; model: string }

export function AdminPage() {
  const { t } = useTranslation()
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
  if (!token) {
    return (
      <Result
        status="403"
        title={<Typography.Title level={2}>{t('admin.accessRequired')}</Typography.Title>}
        subTitle={t('admin.accessRequiredHint')}
      />
    )
  }
  return (
    <section aria-labelledby="admin-title">
      <Typography.Title id="admin-title" level={2}>
        {t('admin.title')}
      </Typography.Title>
      <Typography.Paragraph>{t('admin.description')}</Typography.Paragraph>
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <CatalogCard
          title={t('admin.clusters')}
          loading={clusters.isLoading}
          entries={clusters.data ?? []}
          render={(entry) => entry.name}
        />
        <ExecutorConnections />
        <CatalogCard
          title={t('admin.models')}
          loading={models.isLoading}
          entries={models.data ?? []}
          render={(entry) => `${entry.provider} · ${entry.model}`}
        />
        <SkillAdministration />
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
  const { t } = useTranslation()
  return (
    <Card size="small" title={title} loading={loading}>
      <List
        locale={{ emptyText: t('admin.noEntries') }}
        dataSource={entries}
        renderItem={(entry) => <List.Item>{render(entry)}</List.Item>}
      />
    </Card>
  )
}
