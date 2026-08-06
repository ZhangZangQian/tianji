import {
  AlertOutlined,
  AuditOutlined,
  ClusterOutlined,
  CommentOutlined,
  ControlOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
} from '@ant-design/icons'
import { Button, Menu } from 'antd'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router'

type Props = {
  collapsed: boolean
  onToggle(): void
}

const items = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <DashboardIcon /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <CommentOutlined /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <ControlOutlined /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <AuditOutlined /> },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <AlertOutlined /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <ClusterOutlined /> },
]

/** Dashboard icon in the brand stroke, matching the Tianji star mark. */
function DashboardIcon() {
  return (
    <svg width="1em" height="1em" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <rect x="1.5" y="1.5" width="13" height="13" rx="2" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5 9.5l2-2.5 1.6 2 1.4-1.7 1 1.2" stroke="currentColor" strokeWidth="1.2" fill="none" />
    </svg>
  )
}

/** The Big Dipper asterism — the third star (Tianji) glows amber. */
export function TianjiMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 30 30" fill="none" aria-hidden="true">
      <g stroke="#5c7290" strokeWidth="1.4">
        <line x1="4" y1="22" x2="9" y2="15" />
        <line x1="9" y1="15" x2="14" y2="17" />
        <line x1="14" y1="17" x2="17" y2="12" />
        <line x1="17" y1="12" x2="22" y2="13" />
        <line x1="22" y1="13" x2="25" y2="7" />
      </g>
      <circle cx="4" cy="22" r="1.9" fill="#5c7290" />
      <circle cx="9" cy="15" r="1.9" fill="#5c7290" />
      <circle cx="14" cy="17" r="2.6" fill="#f5b942" />
      <circle cx="17" cy="12" r="1.9" fill="#5c7290" />
      <circle cx="22" cy="13" r="1.9" fill="#5c7290" />
      <circle cx="25" cy="7" r="1.9" fill="#5c7290" />
    </svg>
  )
}

export function PrimaryNavigation({ collapsed, onToggle }: Props) {
  const { t } = useTranslation()
  const location = useLocation()
  return (
    <nav aria-label="Primary navigation">
      <div className="tj-brand">
        <TianjiMark size={30} />
        {!collapsed && (
          <span className="tj-brand__copy">
            <span className="tj-brand__name">天机 · TIANJI</span>
            <span className="tj-brand__sub">INTELLIGENT OPS</span>
          </span>
        )}
      </div>
      <Menu
        mode="inline"
        inlineCollapsed={collapsed}
        selectedKeys={[location.pathname]}
        style={{ borderInlineEnd: 'none', padding: '12px 10px' }}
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
        type="text"
        onClick={onToggle}
        aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
        style={{ margin: '0 12px', width: 'calc(100% - 24px)' }}
        icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
      >
        {!collapsed && t('nav.collapse')}
      </Button>
    </nav>
  )
}
