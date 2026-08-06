import { Button, Modal, Space, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import { useTranslation } from 'react-i18next'

import { layoutTokens } from '@/app/theme/tokens'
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

function skillNameRowSpan(versions: InstalledSkillVersion[], index: number): number {
  const name = versions[index]?.name
  if (!name || versions[index - 1]?.name === name) return 0
  let rowSpan = 1
  while (versions[index + rowSpan]?.name === name) rowSpan += 1
  return rowSpan
}

export function SkillVersionTable({ versions, pendingIds, onSetEnabled, onUpgrade }: SkillVersionTableProps) {
  const { t } = useTranslation()
  const [modal, modalContext] = Modal.useModal()
  const columns: TableColumnsType<InstalledSkillVersion> = [
    {
      title: t('skills.columnSkill'),
      dataIndex: 'name',
      key: 'name',
      width: layoutTokens.standardColumnWidth,
      onCell: (_, index) => ({ rowSpan: skillNameRowSpan(versions, index ?? 0) }),
    },
    {
      title: t('skills.columnDescription'),
      dataIndex: 'description',
      key: 'description',
      width: layoutTokens.wideColumnWidth,
    },
    {
      title: t('skills.columnVersion'),
      key: 'version',
      width: layoutTokens.narrowColumnWidth,
      render: (_, version) => <span title={version.digest}>{abbreviatedDigest(version)}</span>,
    },
    {
      title: t('skills.columnInstalled'),
      dataIndex: 'created_at',
      key: 'created_at',
      width: layoutTokens.standardColumnWidth,
      render: (createdAt: string) => installedAt(createdAt),
    },
    {
      title: t('skills.columnStatus'),
      key: 'status',
      width: layoutTokens.narrowColumnWidth,
      render: (_, version) => (
        <Tag color={version.enabled ? 'success' : 'default'}>{version.enabled ? t('skills.enabled') : t('skills.disabled')}</Tag>
      ),
    },
    {
      title: t('skills.columnActions'),
      key: 'actions',
      width: layoutTokens.wideColumnWidth,
      render: (_, version) => {
        const digest = abbreviatedDigest(version)
        const pending = pendingIds.includes(version.id)
        const enabled = version.enabled
        const statusActionKey = enabled ? 'skills.disableAction' : 'skills.enableAction'
        const statusActionLabel = t(statusActionKey, { name: version.name, digest })
        const setEnabled = () => {
          if (!enabled) {
            onSetEnabled(version, true)
            return
          }
          void modal.confirm({
            title: statusActionLabel,
            okText: t('skills.disable'),
            okButtonProps: { danger: true },
            cancelText: t('common.cancel'),
            onOk: () => onSetEnabled(version, false),
          })
        }
        return (
          <Space size="small">
            <Button
              aria-label={statusActionLabel}
              danger={enabled}
              disabled={pending}
              loading={pending}
              onClick={setEnabled}
              size="small"
            >
              {t(enabled ? 'skills.disable' : 'skills.enable')}
            </Button>
            <Button
              aria-label={t('skills.upgradeAction', { name: version.name, digest })}
              disabled={pending}
              onClick={() => onUpgrade(version)}
              size="small"
            >
              {t('skills.upgrade')}
            </Button>
          </Space>
        )
      },
    },
  ]

  return (
    <>
      {modalContext}
      <Table<InstalledSkillVersion>
        columns={columns}
        dataSource={versions}
        locale={{ emptyText: t('skills.emptyVersions') }}
        onRow={(version) => ({ 'aria-busy': pendingIds.includes(version.id) })}
        pagination={false}
        rowKey="id"
        scroll={{ x: layoutTokens.detailTableScrollWidth }}
        size="small"
      />
    </>
  )
}
