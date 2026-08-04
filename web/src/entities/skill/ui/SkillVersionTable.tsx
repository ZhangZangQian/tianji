import { Button, Space, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'

import type { InstalledSkillVersion } from '@/entities/skill/model/types'

export type SkillVersionTableProps = {
  versions: InstalledSkillVersion[]
  pendingIds: string[]
  onSetEnabled(version: InstalledSkillVersion, enabled: boolean): void
  onUpgrade(version: InstalledSkillVersion): void
}

function abbreviatedDigest(version: InstalledSkillVersion): string {
  return version.digest.slice(0, 8)
}

function installedAt(createdAt: string): string {
  return createdAt.replace('T', ' ').replace(/Z$/, '')
}

export function SkillVersionTable({ versions, pendingIds, onSetEnabled, onUpgrade }: SkillVersionTableProps) {
  const columns: TableColumnsType<InstalledSkillVersion> = [
    { title: 'Skill', dataIndex: 'name', key: 'name', width: 150 },
    { title: 'Description', dataIndex: 'description', key: 'description', width: 260 },
    {
      title: 'Version',
      key: 'version',
      width: 120,
      render: (_, version) => <span title={version.digest}>{abbreviatedDigest(version)}</span>,
    },
    {
      title: 'Installed',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (createdAt: string) => installedAt(createdAt),
    },
    {
      title: 'Status',
      key: 'status',
      width: 110,
      render: (_, version) => <Tag color={version.enabled ? 'success' : 'default'}>{version.enabled ? 'Enabled' : 'Disabled'}</Tag>,
    },
    {
      title: 'Actions',
      key: 'actions',
      width: 220,
      render: (_, version) => {
        const digest = abbreviatedDigest(version)
        const pending = pendingIds.includes(version.id)
        const statusAction = version.enabled ? 'Disable' : 'Enable'
        return (
          <Space size="small">
            <Button
              aria-label={`${statusAction} ${version.name} version ${digest}`}
              disabled={pending}
              loading={pending}
              onClick={() => onSetEnabled(version, !version.enabled)}
              size="small"
            >
              {statusAction}
            </Button>
            <Button
              aria-label={`Upgrade ${version.name} version ${digest}`}
              disabled={pending}
              onClick={() => onUpgrade(version)}
              size="small"
            >
              Upgrade
            </Button>
          </Space>
        )
      },
    },
  ]

  return (
    <Table<InstalledSkillVersion>
      columns={columns}
      dataSource={versions}
      locale={{ emptyText: 'No organization Skills installed' }}
      onRow={(version) => ({ 'aria-busy': pendingIds.includes(version.id) })}
      pagination={false}
      rowKey="id"
      scroll={{ x: 880 }}
      size="small"
    />
  )
}
