import {
  AlertOutlined,
  AuditOutlined,
  CodeOutlined,
  HistoryOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  SettingOutlined,
  ToolOutlined,
} from '@ant-design/icons'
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

const items: NavigationItem[] = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <CodeOutlined /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <HistoryOutlined /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <ToolOutlined /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <AuditOutlined /> },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <AlertOutlined /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <SettingOutlined /> },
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
