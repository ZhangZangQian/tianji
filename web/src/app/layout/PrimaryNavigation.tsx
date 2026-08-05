import {
  AlertOutlined,
  AuditOutlined,
  ClusterOutlined,
  CommentOutlined,
  ControlOutlined,
  DashboardOutlined,
} from '@ant-design/icons'
import { Button, Menu, Space, Typography } from 'antd'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router'

type Props = {
  collapsed: boolean
  onToggle(): void
}

const items = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <DashboardOutlined /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <CommentOutlined /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <ControlOutlined /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <AuditOutlined /> },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <AlertOutlined /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <ClusterOutlined /> },
]

export function PrimaryNavigation({ collapsed, onToggle }: Props) {
  const { t } = useTranslation()
  const location = useLocation()
  return (
    <nav aria-label="Primary navigation">
      <Space orientation="vertical" size="middle" style={{ width: '100%', padding: '16px 12px' }}>
        <Typography.Title level={4} style={{ margin: 0, paddingInline: 12, whiteSpace: 'nowrap' }}>
          {collapsed ? 'TJ' : t('nav.tianjiOperations')}
        </Typography.Title>
        <Menu
          mode="inline"
          inlineCollapsed={collapsed}
          selectedKeys={[location.pathname]}
          items={items.map((item) => {
            const label = t(item.labelKey)
            return {
              key: item.path,
              icon: item.icon,
              label: <NavLink to={item.path}>{label}</NavLink>,
              title: label,
            }
          })}
        />
        <Button
          block
          onClick={onToggle}
          aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
        >
          {collapsed ? '→' : `← ${t('nav.collapse')}`}
        </Button>
      </Space>
    </nav>
  )
}
