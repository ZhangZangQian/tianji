import { MenuFoldOutlined, MenuUnfoldOutlined } from '@ant-design/icons'
import { Button, Menu } from 'antd'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router'

type Props = {
  collapsed: boolean
  onToggle(): void
  /** Pending human-approval decisions. Renders an amber count badge when > 0. */
  pendingApprovals?: number
}

type NavItem = {
  path: string
  labelKey: string
  icon: React.ReactNode
  /** When true, an approval count badge is shown after the label. */
  badge?: boolean
}

/* Brand-stroke icons - thin outlines on currentColor, matching the Tianji
   star mark. Ported from docs/design/workspace-prototype.html so every nav
   item shares one drawing language instead of mixing antd solid glyphs. */
function StrokeIcon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      width="1em"
      height="1em"
      viewBox="0 0 16 16"
      fill="none"
      aria-hidden="true"
      style={{ verticalAlign: '-0.125em' }}
    >
      {children}
    </svg>
  )
}

function WorkspaceIcon() {
  return (
    <StrokeIcon>
      <rect x="1.5" y="1.5" width="13" height="13" rx="2" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5 9.5l2-2.5 1.6 2 1.4-1.7 1 1.2" stroke="currentColor" strokeWidth="1.2" fill="none" />
    </StrokeIcon>
  )
}
function SessionsIcon() {
  return (
    <StrokeIcon>
      <path d="M2 5l6-3 6 3-6 3-6-3z" stroke="currentColor" strokeWidth="1.3" />
      <path d="M2 8l6 3 6-3M2 11l6 3 6-3" stroke="currentColor" strokeWidth="1.3" />
    </StrokeIcon>
  )
}
function OperationsIcon() {
  return (
    <StrokeIcon>
      <circle cx="8" cy="8" r="2.2" stroke="currentColor" strokeWidth="1.4" />
      <path
        d="M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3M3.4 3.4l2.1 2.1M10.5 10.5l2.1 2.1M12.6 3.4l-2.1 2.1M5.5 10.5l-2.1 2.1"
        stroke="currentColor"
        strokeWidth="1.2"
      />
    </StrokeIcon>
  )
}
function ApprovalsIcon() {
  return (
    <StrokeIcon>
      <path
        d="M8 1.8l1.7 3.6 3.9.5-2.9 2.7.7 3.9L8 10.8 4.6 12.5l.7-3.9-2.9-2.7 3.9-.5L8 1.8z"
        stroke="currentColor"
        strokeWidth="1.2"
      />
    </StrokeIcon>
  )
}
function IncidentsIcon() {
  return (
    <StrokeIcon>
      <path d="M8 1.5a6.5 6.5 0 100 13 6.5 6.5 0 000-13z" stroke="currentColor" strokeWidth="1.3" />
      <path d="M8 5v3.2M8 11.5h.01" stroke="currentColor" strokeWidth="1.5" />
    </StrokeIcon>
  )
}
function AdministrationIcon() {
  return (
    <StrokeIcon>
      <circle cx="5.5" cy="5.5" r="2.3" stroke="currentColor" strokeWidth="1.3" />
      <circle cx="11.5" cy="10.5" r="2.3" stroke="currentColor" strokeWidth="1.3" />
      <path d="M5.5 7.8v2.4a1.5 1.5 0 001.5 1.5h3.9" stroke="currentColor" strokeWidth="1.3" />
    </StrokeIcon>
  )
}

const items: NavItem[] = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <WorkspaceIcon /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <SessionsIcon /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <OperationsIcon /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <ApprovalsIcon />, badge: true },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <IncidentsIcon /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <AdministrationIcon /> },
]

/** The Big Dipper asterism - the third star (Tianji) glows amber. */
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

export function PrimaryNavigation({ collapsed, onToggle, pendingApprovals = 0 }: Props) {
  const { t } = useTranslation()
  const location = useLocation()
  const showApprovalBadge = pendingApprovals > 0
  return (
    <nav aria-label="Primary navigation" className="tj-sider">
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
        className="tj-nav"
        mode="inline"
        inlineCollapsed={collapsed}
        selectedKeys={[location.pathname]}
        style={{ borderInlineEnd: 'none' }}
        items={items.map((item) => {
          const label = t(item.labelKey)
          return {
            key: item.path,
            icon: item.icon,
            label: (
              <NavLink to={item.path} className="tj-nav__link">
                <span className="tj-nav__label">{label}</span>
                {item.badge && showApprovalBadge && !collapsed && (
                  <span className="tj-nav__badge" aria-label={`${pendingApprovals} pending approvals`}>
                    {pendingApprovals}
                  </span>
                )}
                {item.badge && showApprovalBadge && collapsed && (
                  <span className="tj-nav__badge tj-nav__badge--dot" aria-label={`${pendingApprovals} pending approvals`} />
                )}
              </NavLink>
            ),
            title: label,
          }
        })}
      />
      <div className="tj-sider__footwrap">
        <Button
          className="tj-sider__toggle"
          type="text"
          onClick={onToggle}
          aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
          icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        >
          {!collapsed && t('nav.collapse')}
        </Button>
        {!collapsed && (
          <div className="tj-sider__foot">
            <span>pilot</span>
            <span>v0.1.0</span>
          </div>
        )}
      </div>
    </nav>
  )
}
