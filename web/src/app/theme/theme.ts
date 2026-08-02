import { theme, type ThemeConfig } from 'antd'

import { semanticTokens } from './tokens'

export type ThemeMode = 'light' | 'dark'

export function createWorkbenchTheme(mode: ThemeMode): ThemeConfig {
  return {
    algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm,
    token: {
      colorPrimary: semanticTokens.color.primary,
      colorInfo: semanticTokens.color.info,
      colorSuccess: semanticTokens.color.success,
      colorWarning: semanticTokens.color.warning,
      colorError: semanticTokens.color.error,
      colorBgBase: mode === 'dark' ? undefined : semanticTokens.color.surface,
      colorBgLayout: mode === 'dark' ? undefined : semanticTokens.color.canvas,
      colorBorder: semanticTokens.color.border,
      colorText: mode === 'dark' ? undefined : semanticTokens.color.text,
      colorTextSecondary: mode === 'dark' ? undefined : semanticTokens.color.textMuted,
      borderRadius: semanticTokens.radius.control,
    },
    components: {
      Layout: {
        siderBg: semanticTokens.color.surface,
        headerBg: semanticTokens.color.surface,
        bodyBg: semanticTokens.color.canvas,
      },
      Menu: {
        itemBg: semanticTokens.color.surface,
        itemSelectedBg: '#E9F0FF',
        itemSelectedColor: semanticTokens.color.primary,
      },
    },
  }
}
