import { useState, type ReactNode } from 'react'
import { Outlet } from 'react-router'

import { AppHeader } from './AppHeader'
import { PrimaryNavigation } from './PrimaryNavigation'

export function AppShell({ content }: { content?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)

  return (
    <div
      className={`tj-app-shell${collapsed ? ' tj-app-shell--collapsed' : ''}`}
      data-testid="app-shell"
    >
      <aside className="tj-sidebar">
        <PrimaryNavigation
          collapsed={collapsed}
          onToggle={() => setCollapsed((value) => !value)}
        />
      </aside>
      <div className="tj-main-shell">
        <header className="tj-topbar">
          <AppHeader />
        </header>
        <main className="tj-main-content" role="main">
          {content ?? <Outlet />}
        </main>
      </div>
    </div>
  )
}
