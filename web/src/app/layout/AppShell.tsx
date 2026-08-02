import { Layout } from 'antd'
import { useState, type ReactNode } from 'react'
import { Outlet } from 'react-router'

import { semanticTokens } from '@/app/theme/tokens'

import { AppHeader } from './AppHeader'
import { PrimaryNavigation } from './PrimaryNavigation'

export function AppShell({ content }: { content?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)
  const [breakpointCollapsed, setBreakpointCollapsed] = useState(false)
  const isCollapsed = collapsed || breakpointCollapsed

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
        style={{ borderRight: `1px solid ${semanticTokens.color.border}` }}
      >
        <PrimaryNavigation collapsed={isCollapsed} onToggle={() => setCollapsed((value) => !value)} />
      </Layout.Sider>
      <Layout>
        <Layout.Header
          style={{ height: 64, padding: 0, borderBottom: `1px solid ${semanticTokens.color.border}` }}
        >
          <AppHeader />
        </Layout.Header>
        <Layout.Content role="main" style={{ padding: 24, minWidth: 0 }}>
          {content ?? <Outlet />}
        </Layout.Content>
      </Layout>
    </Layout>
  )
}
