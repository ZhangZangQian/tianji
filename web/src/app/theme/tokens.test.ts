import { describe, expect, it } from 'vitest'

import {
  colorTokens,
  controlTokens,
  layoutTokens,
  radiusTokens,
  semanticTokens,
  shadowTokens,
  spacingTokens,
  statusBadgeTokens,
  typographyTokens,
} from './tokens'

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

  it('exposes elevation tiers and a reusable focus ring', () => {
    expect(Object.keys(shadowTokens).sort()).toEqual(['focus', 'overlay', 'raised', 'rest'])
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

  it('preserves legacy navigation dimensions in the compatibility alias', () => {
    expect(semanticTokens.layout.navigationWidth).toBe(224)
    expect(semanticTokens.layout.navigationCollapsedWidth).toBe(80)
  })
})
