import { theme } from 'antd'
import { afterEach, describe, expect, it } from 'vitest'

import {
  colorTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  statusBadgeTokens,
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

  it('mirrors reusable control dimensions onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-control-height')).toBe('32px')
    expect(style.getPropertyValue('--tianji-control-input-min-width')).toBe('260px')
    expect(style.getPropertyValue('--tianji-control-input-max-width')).toBe('420px')
    expect(style.getPropertyValue('--tianji-control-input-padding-block')).toBe('4px')
    expect(style.getPropertyValue('--tianji-control-input-padding-inline')).toBe('12px')
  })

  it('mirrors PageHeader typography and structural values onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-text-md')).toBe(`${typographyTokens.textMd}px`)
    expect(style.getPropertyValue('--tianji-text-xl')).toBe(`${typographyTokens.textXl}px`)
    expect(style.getPropertyValue('--tianji-font-weight-semibold')).toBe(
      String(typographyTokens.weightSemibold),
    )
    expect(style.getPropertyValue('--tianji-line-height-tight')).toBe(
      String(typographyTokens.lineHeightTight),
    )
    expect(style.getPropertyValue('--tianji-line-height-base')).toBe(
      String(typographyTokens.lineHeightBase),
    )
    expect(style.getPropertyValue('--tianji-zero')).toBe(String(layoutTokens.zero))
    expect(style.getPropertyValue('--tianji-display-flex')).toBe(layoutTokens.displayFlex)
    expect(style.getPropertyValue('--tianji-align-start')).toBe(layoutTokens.alignStart)
    expect(style.getPropertyValue('--tianji-align-center')).toBe(layoutTokens.alignCenter)
    expect(style.getPropertyValue('--tianji-justify-between')).toBe(layoutTokens.justifyBetween)
    expect(style.getPropertyValue('--tianji-flex-grow')).toBe(String(layoutTokens.flexGrow))
    expect(style.getPropertyValue('--tianji-flex-shrink')).toBe(String(layoutTokens.flexShrink))
    expect(style.getPropertyValue('--tianji-flex-direction-row-reverse')).toBe(
      layoutTokens.flexDirectionRowReverse,
    )
    expect(style.getPropertyValue('--tianji-flex-wrap')).toBe(layoutTokens.flexWrap)
    expect(style.getPropertyValue('--tianji-full-width')).toBe(layoutTokens.fullWidth)
    expect(style.getPropertyValue('--tianji-display-inline-block')).toBe(
      layoutTokens.displayInlineBlock,
    )
    expect(style.getPropertyValue('--tianji-cursor-pointer')).toBe(layoutTokens.cursorPointer)
    expect(style.getPropertyValue('--tianji-transparent')).toBe(layoutTokens.transparent)
  })

  it('mirrors StatusBadge layout and typography values onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-status-badge-display')).toBe(statusBadgeTokens.display)
    expect(style.getPropertyValue('--tianji-status-badge-gap')).toBe(`${statusBadgeTokens.gap}px`)
    expect(style.getPropertyValue('--tianji-status-badge-padding-block')).toBe(
      `${statusBadgeTokens.paddingBlock}px`,
    )
    expect(style.getPropertyValue('--tianji-status-badge-padding-inline')).toBe(
      `${statusBadgeTokens.paddingInline}px`,
    )
    expect(style.getPropertyValue('--tianji-status-badge-font-size')).toBe(
      `${typographyTokens.textXs}px`,
    )
    expect(style.getPropertyValue('--tianji-status-badge-line-height')).toBe(
      `${statusBadgeTokens.lineHeight}px`,
    )
    expect(style.getPropertyValue('--tianji-status-badge-white-space')).toBe(
      statusBadgeTokens.whiteSpace,
    )
  })

  it('mirrors EmptyState layout values onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-flex-direction-column')).toBe('column')
    expect(style.getPropertyValue('--tianji-justify-center')).toBe('center')
    expect(style.getPropertyValue('--tianji-text-align-center')).toBe('center')
    expect(style.getPropertyValue('--tianji-border-style-solid')).toBe('solid')
    expect(style.getPropertyValue('--tianji-text-base')).toBe(`${typographyTokens.textBase}px`)
    expect(style.getPropertyValue('--tianji-readable-text-max-width')).toBe(
      `${layoutTokens.readableTextMaxWidth}px`,
    )
  })

  it('mirrors reusable metadata-list values onto root CSS custom properties', () => {
    applyWorkbenchCssVars()

    const { style } = document.documentElement
    expect(style.getPropertyValue('--tianji-text-xs')).toBe(`${typographyTokens.textXs}px`)
    expect(style.getPropertyValue('--tianji-font-weight-regular')).toBe(
      String(typographyTokens.weightRegular),
    )
    expect(style.getPropertyValue('--tianji-display-grid')).toBe(layoutTokens.displayGrid)
    expect(style.getPropertyValue('--tianji-align-baseline')).toBe(layoutTokens.alignBaseline)
    expect(style.getPropertyValue('--tianji-metadata-label-width')).toBe(
      `${layoutTokens.metadataLabelWidth}px`,
    )
    expect(style.getPropertyValue('--tianji-grid-auto-fill')).toBe(layoutTokens.gridAutoFill)
    expect(style.getPropertyValue('--tianji-word-break')).toBe(layoutTokens.wordBreak)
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
