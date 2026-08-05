import { Alert, Card, Space, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'

import type { ExecutorConnection } from '@/entities/executor/model/types'
import { useExecutorConnections } from '@/features/executor-administration/api/useExecutorConnections'

function displayTimestamp(value: string | null): string {
  return value ? value.replace('T', ' ').replace(/Z$/, '') : 'Never'
}

function errorText(error: unknown): string {
  return error instanceof Error && error.message.trim()
    ? error.message
    : 'Executor connection request failed'
}

const columns: TableColumnsType<ExecutorConnection> = [
  {
    title: 'Cluster',
    dataIndex: 'cluster_id',
    key: 'cluster_id',
  },
  {
    title: 'Executor',
    dataIndex: 'executor_id',
    key: 'executor_id',
    render: (executorId: string | null) => executorId ?? 'Not assigned',
  },
  {
    title: 'Status',
    key: 'status',
    render: (_, connection) => (
      <Tag color={connection.connected ? 'success' : 'default'}>
        {connection.connected ? 'Connected' : 'Disconnected'}
      </Tag>
    ),
  },
  {
    title: 'Last connection',
    dataIndex: 'connected_at',
    key: 'connected_at',
    render: displayTimestamp,
  },
  {
    title: 'Last heartbeat',
    dataIndex: 'last_heartbeat_at',
    key: 'last_heartbeat_at',
    render: displayTimestamp,
  },
]

export function ExecutorConnections() {
  const connections = useExecutorConnections()

  return (
    <Card size="small" title="Executor connections">
      {connections.isLoading ? (
        <Space>
          <Spin aria-label="Loading executor connections" />
          <Typography.Text>Loading executor connections…</Typography.Text>
        </Space>
      ) : connections.isError ? (
        <Alert showIcon title={errorText(connections.error)} type="error" />
      ) : (
        <Table<ExecutorConnection>
          columns={columns}
          dataSource={connections.data ?? []}
          locale={{ emptyText: 'No executor connections reported.' }}
          pagination={false}
          rowKey={(connection) => `${connection.cluster_id}:${connection.executor_id ?? 'unassigned'}`}
          scroll={{ x: 760 }}
          size="small"
        />
      )}
    </Card>
  )
}
