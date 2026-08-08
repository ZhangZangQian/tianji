import { theme, type ThemeConfig } from 'antd'

import { semanticTokens } from './tokens'

export type ThemeMode = 'light' | 'dark'

/**
 * Mirror `semanticTokens` onto CSS custom properties so custom components can
 * be styled from the same single source of truth as Ant Design's theme.
 * A future dark theme only needs to pass a different token set here.
 */
export function applyWorkbenchCssVars(): void {
  const { color, font } = semanticTokens
  const vars: Record<string, string> = {
    '--tianji-ink': color.text,
    '--tianji-ink-2': color.textMuted,
    '--tianji-ink-3': color.textFaint,
    '--tianji-canvas': color.canvas,
    '--tianji-panel': color.surface,
    '--tianji-panel-2': color.surfaceMuted,
    '--tianji-hair': color.border,
    '--tianji-hair-2': color.borderStrong,
    '--tianji-signal': color.primary,
    '--tianji-accent': color.primary,
    '--tianji-signal-ink': color.primaryHover,
    '--tianji-signal-s': color.primarySurface,
    '--tianji-guard': color.warning,
    '--tianji-guard-ink': color.warningHover,
    '--tianji-guard-s': color.warningSurface,
    '--tianji-ok': color.success,
    '--tianji-ok-s': color.successSurface,
    '--tianji-bad': color.error,
    '--tianji-bad-s': color.errorSurface,
    '--tianji-on-ink': color.onInk,
    '--tianji-on-signal': color.onPrimary,
    '--tianji-on-guard': color.onWarning,
    '--tianji-on-ok': color.onSuccess,
    '--tianji-on-bad': color.onError,
    '--tianji-user-bg': color.userBubble,
    '--tianji-user-fg': color.userBubbleText,
    '--tianji-cmd-bg': color.commandBackground,
    '--tianji-cmd-fg': color.commandText,
    '--tianji-cmd-dim': color.commandDim,
    '--tianji-sd-bg': color.siderBackground,
    '--tianji-sd-fg': color.siderText,
    '--tianji-sd-fg-strong': color.siderTextStrong,
    '--tianji-sd-fg-mut': color.siderTextMuted,
    '--tianji-sd-hover': color.siderHover,
    '--tianji-sd-active': color.siderActive,
    '--tianji-sd-active-bd': color.siderActiveBorder,
    '--tianji-sd-line': color.siderLine,
    '--tianji-r': `${semanticTokens.radius.control}px`,
    '--tianji-r-lg': `${semanticTokens.radius.panel}px`,
    '--tianji-rail-w': `${semanticTokens.layout.contextRailWidth}px`,
    '--tianji-display': font.display,
    '--tianji-sans': font.body,
    '--tianji-mono': font.mono,
  }
  const root = document.documentElement
  for (const [name, value] of Object.entries(vars)) {
    root.style.setProperty(name, value)
  }
}

export function createWorkbenchTheme(mode: ThemeMode): ThemeConfig {
  if (mode === 'dark') {
    // The dark theme is a later milestone; fall back to Ant Design's algorithm
    // so the workbench stays usable in dark mode meanwhile.
    return {
      algorithm: theme.darkAlgorithm,
      token: {
        colorPrimary: semanticTokens.color.primary,
        colorInfo: semanticTokens.color.info,
        colorSuccess: semanticTokens.color.success,
        colorWarning: semanticTokens.color.warning,
        colorError: semanticTokens.color.error,
        borderRadius: semanticTokens.radius.control,
      },
    }
  }

  return {
    algorithm: theme.defaultAlgorithm,
    token: {
      colorPrimary: semanticTokens.color.primary,
      colorInfo: semanticTokens.color.info,
      colorSuccess: semanticTokens.color.success,
      colorWarning: semanticTokens.color.warning,
      colorError: semanticTokens.color.error,
      colorBgBase: semanticTokens.color.surface,
      colorBgLayout: semanticTokens.color.canvas,
      colorBorder: semanticTokens.color.border,
      colorBorderSecondary: semanticTokens.color.borderStrong,
      colorText: semanticTokens.color.text,
      colorTextSecondary: semanticTokens.color.textMuted,
      colorTextTertiary: semanticTokens.color.textFaint,
      borderRadius: semanticTokens.radius.control,
      borderRadiusLG: semanticTokens.radius.panel,
      fontFamily: semanticTokens.font.body,
      fontFamilyCode: semanticTokens.font.mono,
    },
    components: {
      Layout: {
        siderBg: semanticTokens.color.siderBackground,
        headerBg: semanticTokens.color.surface,
        bodyBg: semanticTokens.color.canvas,
        headerHeight: 56,
      },
      Menu: {
        itemBg: semanticTokens.color.siderBackground,
        itemSelectedBg: semanticTokens.color.primarySurface,
        itemSelectedColor: semanticTokens.color.primaryHover,
        itemHoverBg: semanticTokens.color.siderHover,
        itemColor: semanticTokens.color.siderText,
        itemHoverColor: semanticTokens.color.siderTextStrong,
        // Tighten inline items toward the prototype's compact instrument-deck
        // nav: 13px / 500 weight, 16px icons, tighter height.
        itemHeight: 34,
        itemMarginInline: 0,
        itemMarginBlock: 2,
        fontSize: 13,
        iconSize: 16,
      },
      Button: {
        primaryShadow: 'none',
        fontWeight: 500,
      },
      Input: {
        activeShadow: '0 0 0 3px rgba(255, 87, 1, 0.18)',
      },
      Card: {
        headerFontSize: 13,
      },
      Table: {
        headerBg: semanticTokens.color.surfaceMuted,
      },
    },
  }
}
