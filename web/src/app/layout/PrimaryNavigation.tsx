import {
  AlertOutlined,
  ApartmentOutlined,
  AppstoreOutlined,
  AuditOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  RocketOutlined,
  SettingOutlined,
} from '@ant-design/icons'
import { Button, Menu } from 'antd'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router'

import styles from './PrimaryNavigation.module.css'

type Props = {
  collapsed: boolean
  onToggle(): void
  /** Pending human-approval decisions. Renders a count badge when > 0. */
  pendingApprovals?: number
}

type NavItem = {
  path: string
  labelKey: string
  icon: React.ReactNode
  /** When true, an approval count badge is shown after the label. */
  badge?: boolean
}

const items: NavItem[] = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <RocketOutlined /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <AppstoreOutlined /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <ApartmentOutlined /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <AuditOutlined />, badge: true },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <AlertOutlined /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <SettingOutlined /> },
]

export function PrimaryNavigation({ collapsed, onToggle, pendingApprovals = 0 }: Props) {
  const { t } = useTranslation()
  const location = useLocation()
  const showApprovalBadge = pendingApprovals > 0
  const pendingApprovalLabel = `${pendingApprovals} ${t('workspace.pending')} ${t('nav.approvals')}`

  return (
    <nav aria-label="Primary navigation" className={styles.nav}>
      <div className={styles.nav__brand}>
        {!collapsed && <span className={styles.nav__brandText}>{t('header.appTitle')}</span>}
      </div>
      <Menu
        mode="inline"
        inlineCollapsed={collapsed}
        selectedKeys={[location.pathname]}
        className={styles.nav__menu}
        items={items.map((item) => {
          const label = t(item.labelKey)
          return {
            key: item.path,
            icon: item.badge ? (
              <span className={styles.nav__approvalIcon}>
                {item.icon}
                {showApprovalBadge && collapsed && (
                  <span
                    className={`${styles.nav__badge} ${styles['nav__badge--dot']}`}
                    role="status"
                    aria-label={pendingApprovalLabel}
                  />
                )}
              </span>
            ) : (
              item.icon
            ),
            label: (
              <NavLink to={item.path} className={styles.nav__link}>
                <span className={styles.nav__label}>{label}</span>
                {item.badge && showApprovalBadge && !collapsed && (
                  <span
                    className={styles.nav__badge}
                    aria-label={pendingApprovalLabel}
                  >
                    {pendingApprovals}
                  </span>
                )}
              </NavLink>
            ),
            title: label,
          }
        })}
      />
      <div className={styles.nav__footer}>
        <Button
          className={styles.nav__toggle}
          type="text"
          onClick={onToggle}
          aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
          icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        >
          {!collapsed && t('nav.collapse')}
        </Button>
      </div>
    </nav>
  )
}
