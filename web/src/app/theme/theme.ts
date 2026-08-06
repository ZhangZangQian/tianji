import { theme, type ThemeConfig } from 'antd'

import {
  colorTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  typographyTokens,
} from './tokens'

export type ThemeMode = 'light' | 'dark'

/**
 * Mirror design tokens onto CSS custom properties so custom components can
 * be styled from the same single source of truth as Ant Design's theme.
 * Dark mode (later milestone) only needs to swap the variable values.
 */
export function applyWorkbenchCssVars(): void {
  const root = document.documentElement
  const vars: Record<string, string> = {
    '--tianji-bg-canvas': colorTokens.gray[1],
    '--tianji-bg-surface': colorTokens.gray[2],
    '--tianji-bg-hover': colorTokens.gray[3],
    '--tianji-border-subtle': colorTokens.gray[4],
    '--tianji-border-default': colorTokens.gray[5],
    '--tianji-text-primary': colorTokens.gray[9],
    '--tianji-text-emphasis': colorTokens.gray[10],
    '--tianji-text-strong': colorTokens.gray[11],
    '--tianji-text-muted': colorTokens.gray[8],
    '--tianji-text-faint': colorTokens.gray[7],
    '--tianji-text-disabled': colorTokens.gray[6],
    '--tianji-accent-bg': colorTokens.accent[1],
    '--tianji-accent-bg-strong': colorTokens.accent[2],
    '--tianji-accent-border': colorTokens.accent[3],
    '--tianji-accent': colorTokens.accent[9],
    '--tianji-accent-hover': colorTokens.accent[10],
    '--tianji-accent-active': colorTokens.accent[11],
    '--tianji-success': colorTokens.success,
    '--tianji-success-bg': colorTokens.successBg,
    '--tianji-warning': colorTokens.warning,
    '--tianji-warning-bg': colorTokens.warningBg,
    '--tianji-error': colorTokens.error,
    '--tianji-error-bg': colorTokens.errorBg,
    '--tianji-info': colorTokens.info,
    '--tianji-info-bg': colorTokens.infoBg,
    '--tianji-user-bubble': colorTokens.userBubble,
    '--tianji-user-bubble-text': colorTokens.userBubbleText,
    '--tianji-code-bg': colorTokens.codeBg,
    '--tianji-code-text': colorTokens.codeText,
    '--tianji-font-sans': typographyTokens.fontSans,
    '--tianji-font-mono': typographyTokens.fontMono,
    '--tianji-radius-sm': `${radiusTokens.sm}px`,
    '--tianji-radius-md': `${radiusTokens.md}px`,
    '--tianji-radius-lg': `${radiusTokens.lg}px`,
    '--tianji-radius-xl': `${radiusTokens.xl}px`,
    '--tianji-radius-full': `${radiusTokens.full}px`,
    '--tianji-shadow-rest': shadowTokens.rest,
    '--tianji-shadow-raised': shadowTokens.raised,
    '--tianji-shadow-overlay': shadowTokens.overlay,
    '--tianji-space-1': `${spacingTokens.space1}px`,
    '--tianji-space-2': `${spacingTokens.space2}px`,
    '--tianji-space-3': `${spacingTokens.space3}px`,
    '--tianji-space-4': `${spacingTokens.space4}px`,
    '--tianji-space-6': `${spacingTokens.space6}px`,
    '--tianji-space-8': `${spacingTokens.space8}px`,
    '--tianji-nav-width': `${layoutTokens.navWidth}px`,
    '--tianji-nav-collapsed-width': `${layoutTokens.navCollapsedWidth}px`,
    '--tianji-topbar-height': `${layoutTokens.topbarHeight}px`,
    '--tianji-content-max-width': `${layoutTokens.contentMaxWidth}px`,
    '--tianji-content-padding': `${layoutTokens.contentPadding}px`,
    '--tianji-context-rail-width': `${layoutTokens.contextRailWidth}px`,
    // Temporary aliases for existing custom CSS and inline styles.
    '--tianji-ink': colorTokens.gray[9],
    '--tianji-ink-2': colorTokens.gray[8],
    '--tianji-ink-3': colorTokens.gray[7],
    '--tianji-canvas': colorTokens.gray[1],
    '--tianji-panel': colorTokens.gray[2],
    '--tianji-panel-2': colorTokens.gray[3],
    '--tianji-hair': colorTokens.gray[4],
    '--tianji-hair-2': colorTokens.gray[5],
    '--tianji-signal': colorTokens.accent[9],
    '--tianji-signal-ink': colorTokens.accent[10],
    '--tianji-signal-s': colorTokens.accent[1],
    '--tianji-guard': colorTokens.warning,
    '--tianji-guard-ink': colorTokens.warning,
    '--tianji-guard-s': colorTokens.warningBg,
    '--tianji-ok': colorTokens.success,
    '--tianji-ok-s': colorTokens.successBg,
    '--tianji-bad': colorTokens.error,
    '--tianji-bad-s': colorTokens.errorBg,
    '--tianji-on-ink': colorTokens.gray[1],
    '--tianji-on-signal': colorTokens.gray[1],
    '--tianji-on-guard': colorTokens.gray[1],
    '--tianji-on-ok': colorTokens.gray[1],
    '--tianji-on-bad': colorTokens.gray[1],
    '--tianji-user-bg': colorTokens.userBubble,
    '--tianji-user-fg': colorTokens.userBubbleText,
    '--tianji-cmd-bg': colorTokens.codeBg,
    '--tianji-cmd-fg': colorTokens.codeText,
    '--tianji-cmd-dim': colorTokens.gray[6],
    '--tianji-sd-bg': colorTokens.gray[2],
    '--tianji-sd-fg': colorTokens.gray[8],
    '--tianji-sd-fg-strong': colorTokens.gray[10],
    '--tianji-sd-fg-mut': colorTokens.gray[7],
    '--tianji-sd-hover': colorTokens.gray[3],
    '--tianji-sd-active': colorTokens.accent[1],
    '--tianji-sd-active-bd': colorTokens.accent[3],
    '--tianji-sd-line': colorTokens.gray[4],
    '--tianji-r': `${radiusTokens.md}px`,
    '--tianji-r-lg': `${radiusTokens.lg}px`,
    '--tianji-rail-w': `${layoutTokens.contextRailWidth}px`,
    '--tianji-sans': typographyTokens.fontSans,
    '--tianji-mono': typographyTokens.fontMono,
  }

  for (const [name, value] of Object.entries(vars)) {
    root.style.setProperty(name, value)
  }
}

export function createWorkbenchTheme(mode: ThemeMode): ThemeConfig {
  if (mode === 'dark') {
    return {
      algorithm: theme.darkAlgorithm,
      token: {
        colorPrimary: colorTokens.accent[9],
        colorInfo: colorTokens.info,
        colorSuccess: colorTokens.success,
        colorWarning: colorTokens.warning,
        colorError: colorTokens.error,
        borderRadius: radiusTokens.md,
        fontFamily: typographyTokens.fontSans,
      },
    }
  }

  return {
    algorithm: theme.defaultAlgorithm,
    token: {
      colorPrimary: colorTokens.accent[9],
      colorInfo: colorTokens.info,
      colorSuccess: colorTokens.success,
      colorWarning: colorTokens.warning,
      colorError: colorTokens.error,
      colorBgBase: colorTokens.gray[2],
      colorBgLayout: colorTokens.gray[1],
      colorBgContainer: colorTokens.gray[2],
      colorBorder: colorTokens.gray[4],
      colorBorderSecondary: colorTokens.gray[5],
      colorText: colorTokens.gray[9],
      colorTextSecondary: colorTokens.gray[8],
      colorTextTertiary: colorTokens.gray[7],
      colorTextQuaternary: colorTokens.gray[6],
      borderRadius: radiusTokens.md,
      borderRadiusLG: radiusTokens.lg,
      borderRadiusSM: radiusTokens.sm,
      fontFamily: typographyTokens.fontSans,
      fontFamilyCode: typographyTokens.fontMono,
      fontSize: typographyTokens.textBase,
      controlHeight: spacingTokens.space8,
      boxShadow: shadowTokens.overlay,
      boxShadowSecondary: shadowTokens.raised,
      boxShadowTertiary: shadowTokens.rest,
    },
    components: {
      Layout: {
        siderBg: colorTokens.gray[2],
        headerBg: colorTokens.gray[2],
        bodyBg: colorTokens.gray[1],
        headerHeight: layoutTokens.topbarHeight,
      },
      Menu: {
        itemBg: 'transparent',
        itemColor: colorTokens.gray[8],
        itemHoverBg: colorTokens.gray[3],
        itemHoverColor: colorTokens.gray[10],
        itemSelectedBg: colorTokens.accent[1],
        itemSelectedColor: colorTokens.accent[11],
        itemHeight: typographyTokens.text4xl,
        itemMarginInline: spacingTokens.space2,
        itemMarginBlock: radiusTokens.sm / 2,
        itemBorderRadius: radiusTokens.md,
        fontSize: typographyTokens.textBase,
        iconSize: spacingTokens.space4,
      },
      Button: {
        primaryShadow: 'none',
        fontWeight: typographyTokens.weightMedium,
        borderRadius: radiusTokens.md,
        controlHeight: spacingTokens.space8,
      },
      Card: {
        headerFontSize: typographyTokens.textMd,
        borderRadiusLG: radiusTokens.lg,
        boxShadowTertiary: shadowTokens.rest,
      },
      Table: {
        headerBg: colorTokens.gray[3],
        headerColor: colorTokens.gray[10],
        rowHoverBg: colorTokens.gray[3],
        borderColor: colorTokens.gray[4],
      },
      Tag: {
        borderRadiusSM: radiusTokens.sm,
      },
    },
  }
}
