import { describe, expect, it } from 'vitest'
import * as tokens from './tokens'

import {
  colorTokens,
  controlTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  statusBadgeTokens,
  typographyTokens,
} from './tokens'

function relativeLuminance(hex: string): number {
  const channels = [1, 3, 5].map((offset) => Number.parseInt(hex.slice(offset, offset + 2), 16) / 255)
  const linear = channels.map((channel) =>
    channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4,
  )
  return 0.2126 * linear[0]! + 0.7152 * linear[1]! + 0.0722 * linear[2]!
}

function contrastRatio(foreground: string, background: string): number {
  const lighter = Math.max(relativeLuminance(foreground), relativeLuminance(background))
  const darker = Math.min(relativeLuminance(foreground), relativeLuminance(background))
  return (lighter + 0.05) / (darker + 0.05)
}

describe('Tianji Modern tokens', () => {
  it('exposes 12-step gray scale', () => {
    expect(Object.keys(colorTokens.gray)).toHaveLength(12)
    expect(colorTokens.gray[1]).toBe('#FCFCFD')
    expect(colorTokens.gray[12]).toBe('#000000')
  })

  it('uses Linear-class accent as primary', () => {
    expect(colorTokens.accent[9]).toBe('#5E6AD2')
    expect(colorTokens.accent[10]).toBe('#4F56C4')
    expect(colorTokens.accent[11]).toBe('#3F46A8')
  })

  it('constrains spacing to 4px grid', () => {
    const allowed = new Set([4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80])
    for (const v of Object.values(spacingTokens)) {
      expect(allowed.has(v)).toBe(true)
    }
  })

  it('constrains radius to five values', () => {
    expect(Object.values(radiusTokens).sort((a, b) => a - b)).toEqual([4, 6, 8, 12, 9999])
  })

  it('exposes exactly three shadow tiers', () => {
    expect(Object.keys(shadowTokens).sort()).toEqual(['overlay', 'raised', 'rest'])
  })

  it('defines compact text-entry metrics on the spacing scale', () => {
    expect(controlTokens).toMatchObject({
      height: spacingTokens.space8,
      inputMinWidth: 260,
      inputMaxWidth: 420,
      inputPaddingBlock: spacingTokens.space1,
      inputPaddingInline: spacingTokens.space3,
    })
  })

  it('constrains font weight to 400/500/600', () => {
    const weights = [
      typographyTokens.weightRegular,
      typographyTokens.weightMedium,
      typographyTokens.weightSemibold,
    ]
    expect(weights).toEqual([400, 500, 600])
  })

  it('matches layout spec', () => {
    expect(layoutTokens.navWidth).toBe(240)
    expect(layoutTokens.navCollapsedWidth).toBe(64)
    expect(layoutTokens.topbarHeight).toBe(64)
    expect(layoutTokens.contentMaxWidth).toBe(1200)
    expect(layoutTokens.contentPadding).toBe(32)
    expect(layoutTokens.contextRailWidth).toBe(280)
    expect(layoutTokens.readableTextMaxWidth).toBe(480)
    expect((layoutTokens as Record<string, unknown>).detailPanelWidth).toBe(360)
  })

  it('provides WCAG AA semantic text colors for every small status badge', () => {
    const semanticColors = colorTokens as typeof colorTokens & {
      successText?: string
      warningText?: string
      errorText?: string
      infoText?: string
    }
    const pairs = [
      [semanticColors.successText ?? '#FFFFFF', colorTokens.successBg],
      [semanticColors.warningText ?? '#FFFFFF', colorTokens.warningBg],
      [semanticColors.errorText ?? '#FFFFFF', colorTokens.errorBg],
      [semanticColors.infoText ?? '#FFFFFF', colorTokens.infoBg],
      [colorTokens.gray[8], colorTokens.gray[3]],
      [colorTokens.accent[11], colorTokens.accent[1]],
    ]

    for (const [foreground, background] of pairs) {
      expect(contrastRatio(foreground!, background!)).toBeGreaterThanOrEqual(4.5)
    }
    expect(contrastRatio(colorTokens.gray[9], colorTokens.warning)).toBeGreaterThanOrEqual(4.5)
  })

  it('provides readable link and inline-code colors for inverted user bubbles', () => {
    const bubbleColors = colorTokens as typeof colorTokens & {
      userBubbleLink?: string
      userBubbleCodeBg?: string
      userBubbleCodeText?: string
    }

    expect(
      contrastRatio(bubbleColors.userBubbleLink ?? '#111827', colorTokens.userBubble),
    ).toBeGreaterThanOrEqual(4.5)
    expect(
      contrastRatio(
        bubbleColors.userBubbleCodeText ?? '#4B5563',
        bubbleColors.userBubbleCodeBg ?? '#4B5563',
      ),
    ).toBeGreaterThanOrEqual(4.5)
  })

  it('defines compact metrics for inline status badges', () => {
    expect(statusBadgeTokens).toMatchObject({
      display: 'inline-flex',
      gap: spacingTokens.space1,
      paddingBlock: spacingTokens.space1,
      paddingInline: spacingTokens.space2,
      lineHeight: 18,
      whiteSpace: 'nowrap',
    })
  })

  it('does not expose the removed compatibility alias', () => {
    expect(tokens).not.toHaveProperty('semantic' + 'Tokens')
  })
})
