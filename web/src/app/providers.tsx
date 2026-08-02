import { QueryClientProvider } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider } from 'antd'
import type { ReactNode } from 'react'

import { AppErrorBoundary } from './errors/AppErrorBoundary'
import { queryClient } from './query-client'
import { createWorkbenchTheme } from './theme/theme'

const workbenchTheme = createWorkbenchTheme('light')

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <ConfigProvider theme={workbenchTheme}>
      <AntApp>
        <AppErrorBoundary>
          <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        </AppErrorBoundary>
      </AntApp>
    </ConfigProvider>
  )
}
