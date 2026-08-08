import { Layout } from 'antd'
import { useEffect, useState, type ReactNode } from 'react'
import { Outlet } from 'react-router'

import { semanticTokens } from '@/app/theme/tokens'

import { AppHeader } from './AppHeader'
import { PrimaryNavigation } from './PrimaryNavigation'

export function AppShell({ content }: { content?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)
  const [breakpointCollapsed, setBreakpointCollapsed] = useState(false)
  const isCollapsed = collapsed || breakpointCollapsed
  // Pending human-approval count. Wired to the approvals list hook when that
  // data source lands; until then it is 0 so the amber badge stays hidden.
  const pendingApprovals = 0

  useEffect(() => {
    const handleScroll = () => window.scrollTo({ top: 0 })
    window.addEventListener('scroll', handleScroll)
    return () => window.removeEventListener('scroll', handleScroll)
  }, [])

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Layout.Sider
        theme="light"
        width={semanticTokens.layout.navigationWidth}
        collapsedWidth={semanticTokens.layout.navigationCollapsedWidth}
        collapsed={isCollapsed}
        breakpoint="lg"
        trigger={null}
        onBreakpoint={setBreakpointCollapsed}
        style={{ position: 'sticky', top: 0, height: '100vh', borderRight: `1px solid var(--tianji-sd-line)` }}
      >
        <PrimaryNavigation
          collapsed={isCollapsed}
          onToggle={() => setCollapsed((value) => !value)}
          pendingApprovals={pendingApprovals}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header
          style={{
            position: 'sticky',
            top: 0,
            zIndex: 30,
            height: 56,
            lineHeight: '56px',
            padding: 0,
            borderBottom: `1px solid var(--tianji-hair)`,
          }}
        >
          <AppHeader />
        </Layout.Header>
        <Layout.Content role="main" style={{ padding: 0, minWidth: 0 }}>
          {content ?? <Outlet />}
        </Layout.Content>
      </Layout>
    </Layout>
  )
}
