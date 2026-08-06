import { Alert, Card, Space, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useTranslation } from 'react-i18next'

import { layoutTokens } from '@/app/theme/tokens'
import type { ExecutorConnection } from '@/entities/executor/model/types'
import { useExecutorConnections } from '@/features/executor-administration/api/useExecutorConnections'

function displayTimestamp(t: (key: string) => string, value: string | null): string {
  return value ? value.replace('T', ' ').replace(/Z$/, '') : t('executor.never')
}

function errorText(t: (key: string) => string, error: unknown): string {
  return error instanceof Error && error.message.trim()
    ? error.message
    : t('executor.requestFailed')
}

export function ExecutorConnections() {
  const { t } = useTranslation()
  const connections = useExecutorConnections()

  const columns: TableColumnsType<ExecutorConnection> = [
    {
      title: t('executor.columnCluster'),
      dataIndex: 'cluster_id',
      key: 'cluster_id',
    },
    {
      title: t('executor.columnExecutor'),
      dataIndex: 'executor_id',
      key: 'executor_id',
      render: (executorId: string | null) => executorId ?? t('executor.notAssigned'),
    },
    {
      title: t('executor.columnStatus'),
      key: 'status',
      render: (_, connection) => (
        <Tag color={connection.connected ? 'success' : 'default'}>
          {connection.connected ? t('executor.connected') : t('executor.disconnected')}
        </Tag>
      ),
    },
    {
      title: t('executor.columnLastConnection'),
      dataIndex: 'connected_at',
      key: 'connected_at',
      render: (value: string | null) => displayTimestamp(t, value),
    },
    {
      title: t('executor.columnLastHeartbeat'),
      dataIndex: 'last_heartbeat_at',
      key: 'last_heartbeat_at',
      render: (value: string | null) => displayTimestamp(t, value),
    },
  ]

  return (
    <Card size="small" title={t('executor.title')}>
      {connections.isLoading ? (
        <Space>
          <Spin aria-label={t('executor.loadingLabel')} />
          <Typography.Text>{t('executor.loading')}</Typography.Text>
        </Space>
      ) : connections.isError ? (
        <Alert showIcon title={errorText(t, connections.error)} type="error" />
      ) : (
        <Table<ExecutorConnection>
          columns={columns}
          dataSource={connections.data ?? []}
          locale={{ emptyText: t('executor.noConnections') }}
          pagination={false}
          rowKey={(connection) => `${connection.cluster_id}:${connection.executor_id ?? 'unassigned'}`}
          scroll={{ x: layoutTokens.compactTableScrollWidth }}
          size="small"
        />
      )}
    </Card>
  )
}
