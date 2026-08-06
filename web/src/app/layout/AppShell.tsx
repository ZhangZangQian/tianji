import { Layout } from 'antd'
import { useEffect, useState, type ReactNode } from 'react'
import { Outlet } from 'react-router'

import { layoutTokens } from '@/app/theme/tokens'

import { AppHeader } from './AppHeader'
import styles from './AppShell.module.css'
import { PrimaryNavigation } from './PrimaryNavigation'

export function AppShell({ content }: { content?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)
  const [breakpointCollapsed, setBreakpointCollapsed] = useState(false)
  const isCollapsed = collapsed || breakpointCollapsed

  useEffect(() => {
    const handleScroll = () => window.scrollTo({ top: 0 })
    window.addEventListener('scroll', handleScroll)
    return () => window.removeEventListener('scroll', handleScroll)
  }, [])

  return (
    <Layout className={styles.appShell}>
      <Layout.Sider
        theme="light"
        width={layoutTokens.navWidth}
        collapsedWidth={layoutTokens.navCollapsedWidth}
        collapsed={isCollapsed}
        breakpoint="lg"
        trigger={null}
        onBreakpoint={setBreakpointCollapsed}
        className={styles.appShell__sider}
      >
        <PrimaryNavigation
          collapsed={isCollapsed}
          onToggle={() => setCollapsed((value) => !value)}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header className={styles.appShell__topbar}>
          <AppHeader />
        </Layout.Header>
        <Layout.Content role="main" className={styles.appShell__content}>
          <div className={styles.appShell__contentInner}>{content ?? <Outlet />}</div>
        </Layout.Content>
      </Layout>
    </Layout>
  )
}
