import { afterEach, describe, expect, it } from 'vitest'

import { semanticTokens } from './tokens'
import { applyWorkbenchCssVars, createWorkbenchTheme } from './theme'

describe('Agentic workbench theme', () => {
  afterEach(() => document.documentElement.removeAttribute('style'))

  it('uses the selected Agentic palette and typography', () => {
    expect(semanticTokens.color.primary).toBe('#FF5701')
    expect(semanticTokens.color.canvas).toBe('#F6F6F1')
    expect(semanticTokens.font.display).toContain('Playfair Display')
    expect(createWorkbenchTheme('light').token?.colorPrimary).toBe('#FF5701')
  })

  it('publishes Agentic CSS variables', () => {
    applyWorkbenchCssVars()

    expect(document.documentElement.style.getPropertyValue('--tianji-accent')).toBe('#FF5701')
    expect(document.documentElement.style.getPropertyValue('--tianji-canvas')).toBe('#F6F6F1')
    expect(document.documentElement.style.getPropertyValue('--tianji-display')).toContain(
      'Playfair Display',
    )
  })
})
