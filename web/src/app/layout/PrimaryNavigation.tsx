import {
  AlertOutlined,
  AuditOutlined,
  ClusterOutlined,
  CommentOutlined,
  ControlOutlined,
  DashboardOutlined,
} from '@ant-design/icons'
import { Button, Menu, Space, Typography } from 'antd'
import { NavLink, useLocation } from 'react-router'

type Props = {
  collapsed: boolean
  onToggle(): void
}

const items = [
  { path: '/workspace', label: 'Workspace', icon: <DashboardOutlined /> },
  { path: '/sessions', label: 'Sessions', icon: <CommentOutlined /> },
  { path: '/operations', label: 'Operations', icon: <ControlOutlined /> },
  { path: '/approvals', label: 'Approvals', icon: <AuditOutlined /> },
  { path: '/incidents', label: 'Incidents', icon: <AlertOutlined /> },
  { path: '/admin', label: 'Administration', icon: <ClusterOutlined /> },
]

export function PrimaryNavigation({ collapsed, onToggle }: Props) {
  const location = useLocation()
  return (
    <nav aria-label="Primary navigation">
      <Space orientation="vertical" size="middle" style={{ width: '100%', padding: '16px 12px' }}>
        <Typography.Title level={4} style={{ margin: 0, paddingInline: 12, whiteSpace: 'nowrap' }}>
          {collapsed ? 'TJ' : 'Tianji Operations'}
        </Typography.Title>
        <Menu
          mode="inline"
          inlineCollapsed={collapsed}
          selectedKeys={[location.pathname]}
          items={items.map((item) => ({
            key: item.path,
            icon: item.icon,
            label: <NavLink to={item.path}>{item.label}</NavLink>,
            title: item.label,
          }))}
        />
        <Button block onClick={onToggle} aria-label={`${collapsed ? 'Expand' : 'Collapse'} navigation`}>
          {collapsed ? '→' : '← Collapse'}
        </Button>
      </Space>
    </nav>
  )
}
