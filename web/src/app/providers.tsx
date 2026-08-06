import { QueryClientProvider } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider } from 'antd'
import enUS from 'antd/locale/en_US'
import zhCN from 'antd/locale/zh_CN'
import { useEffect, type ReactNode } from 'react'

import { useLocale } from '@/shared/i18n/hooks/useLocale'

import { AppErrorBoundary } from './errors/AppErrorBoundary'
import { queryClient } from './query-client'
import { applyWorkbenchCssVars, createWorkbenchTheme } from './theme/theme'

const workbenchTheme = createWorkbenchTheme('light')

export function AppProviders({ children }: { children: ReactNode }) {
  const { locale } = useLocale()
  useEffect(() => {
    applyWorkbenchCssVars()
  }, [])
  return (
    <ConfigProvider theme={workbenchTheme} locale={locale === 'zh-CN' ? zhCN : enUS}>
      <AntApp>
        <AppErrorBoundary>
          <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        </AppErrorBoundary>
      </AntApp>
    </ConfigProvider>
  )
}
