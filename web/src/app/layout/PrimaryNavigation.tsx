import { MenuFoldOutlined, MenuUnfoldOutlined } from '@ant-design/icons'
import { Button } from 'antd'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'

type Props = {
  collapsed: boolean
  onToggle(): void
}

type NavigationItem = {
  path: string
  labelKey: string
  icon: ReactNode
}

function StrokeIcon({ children }: { children: ReactNode }) {
  return (
    <svg width="1em" height="1em" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      {children}
    </svg>
  )
}

function WorkspaceIcon() {
  return (
    <StrokeIcon>
      <rect x="1.5" y="1.5" width="13" height="13" rx="2" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5 9.5l2-2.5 1.6 2 1.4-1.7 1 1.2" stroke="currentColor" strokeWidth="1.2" />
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
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.3" />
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

const items: NavigationItem[] = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <WorkspaceIcon /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <SessionsIcon /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <OperationsIcon /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <ApprovalsIcon /> },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <IncidentsIcon /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <AdministrationIcon /> },
]

export function PrimaryNavigation({ collapsed, onToggle }: Props) {
  const { t } = useTranslation()

  return (
    <nav
      aria-label="Primary navigation"
      className={`tj-nav${collapsed ? ' tj-nav--collapsed' : ''}`}
    >
      <div className="tj-brand">
        <span className="tj-brand__mark" aria-hidden="true">
          T
        </span>
        <span className="tj-brand__copy">
          <strong>Tianji</strong>
          <span>{t('header.appTitle')}</span>
        </span>
      </div>
      <ul className="tj-nav__list">
        {items.map((item) => {
          const label = t(item.labelKey)
          return (
            <li key={item.path}>
              <NavLink
                to={item.path}
                aria-label={label}
                title={collapsed ? label : undefined}
                className={({ isActive }) =>
                  `tj-nav__item${isActive ? ' tj-nav__item--active' : ''}`
                }
              >
                <span className="tj-nav__icon" aria-hidden="true">
                  {item.icon}
                </span>
                <span className="tj-nav__label">{label}</span>
              </NavLink>
            </li>
          )
        })}
      </ul>
      <Button
        className="tj-nav__toggle"
        type="text"
        onClick={onToggle}
        aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
        icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
      >
        {!collapsed && t('nav.collapse')}
      </Button>
    </nav>
  )
}
