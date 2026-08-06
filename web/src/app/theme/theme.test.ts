import { theme } from 'antd'
import { afterEach, describe, expect, it } from 'vitest'

import {
  colorTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  typographyTokens,
} from './tokens'
import { applyWorkbenchCssVars, createWorkbenchTheme } from './theme'

describe('workbench theme', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('style')
  })

  it('mirrors workbench tokens onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-bg-canvas')).toBe(colorTokens.gray[1])
    expect(style.getPropertyValue('--tianji-accent')).toBe(colorTokens.accent[9])
    expect(style.getPropertyValue('--tianji-font-sans')).toBe(typographyTokens.fontSans)
    expect(style.getPropertyValue('--tianji-radius-md')).toBe(`${radiusTokens.md}px`)
    expect(style.getPropertyValue('--tianji-shadow-overlay')).toBe(shadowTokens.overlay)
    expect(style.getPropertyValue('--tianji-space-4')).toBe(`${spacingTokens.space4}px`)
    expect(style.getPropertyValue('--tianji-nav-width')).toBe(`${layoutTokens.navWidth}px`)
  })

  it('mirrors structural layout values onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-viewport-height')).toBe('100vh')
    expect(style.getPropertyValue('--tianji-edge-offset')).toBe('0px')
    expect(style.getPropertyValue('--tianji-border-width')).toBe('1px')
    expect(style.getPropertyValue('--tianji-topbar-z-index')).toBe('30')
    expect(style.getPropertyValue('--tianji-full-height')).toBe('100%')
    expect(style.getPropertyValue('--tianji-letter-spacing-normal')).toBe('0px')
  })

  it('preserves legacy CSS variables while shipped styles migrate', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    const legacyVariableNames = [
      '--tianji-ink',
      '--tianji-ink-2',
      '--tianji-ink-3',
      '--tianji-canvas',
      '--tianji-panel',
      '--tianji-panel-2',
      '--tianji-hair',
      '--tianji-hair-2',
      '--tianji-signal',
      '--tianji-signal-ink',
      '--tianji-signal-s',
      '--tianji-guard',
      '--tianji-guard-ink',
      '--tianji-guard-s',
      '--tianji-ok',
      '--tianji-ok-s',
      '--tianji-bad',
      '--tianji-bad-s',
      '--tianji-on-guard',
      '--tianji-user-bg',
      '--tianji-user-fg',
      '--tianji-cmd-bg',
      '--tianji-cmd-fg',
      '--tianji-sd-fg-mut',
      '--tianji-sd-fg-strong',
      '--tianji-sd-line',
      '--tianji-r',
      '--tianji-r-lg',
      '--tianji-rail-w',
      '--tianji-sans',
      '--tianji-mono',
    ]

    for (const name of legacyVariableNames) {
      expect(style.getPropertyValue(name)).not.toBe('')
    }
  })

  it('creates token-backed Ant Design themes for light and dark modes', () => {
    expect(createWorkbenchTheme('light')).toMatchObject({
      algorithm: theme.defaultAlgorithm,
      token: {
        colorPrimary: colorTokens.accent[9],
        colorPrimaryHover: colorTokens.accent[10],
        colorPrimaryActive: colorTokens.accent[11],
        colorBgLayout: colorTokens.gray[1],
        colorBgContainer: colorTokens.gray[2],
        colorTextQuaternary: colorTokens.gray[6],
        borderRadius: radiusTokens.md,
        fontFamily: typographyTokens.fontSans,
        fontFamilyCode: typographyTokens.fontMono,
        boxShadow: shadowTokens.overlay,
      },
      components: {
        Layout: { headerHeight: layoutTokens.topbarHeight },
        Menu: {
          itemHeight: typographyTokens.text4xl,
          itemMarginBlock: spacingTokens.space1,
          iconSize: spacingTokens.space4,
        },
        Button: { controlHeight: spacingTokens.space8 },
      },
    })

    expect(createWorkbenchTheme('dark')).toMatchObject({
      algorithm: theme.darkAlgorithm,
      token: {
        colorPrimary: colorTokens.accent[9],
        colorPrimaryHover: colorTokens.accent[10],
        colorPrimaryActive: colorTokens.accent[11],
        fontFamily: typographyTokens.fontSans,
      },
    })
  })
})
