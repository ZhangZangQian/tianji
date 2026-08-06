import { describe, expect, it } from 'vitest'

import html from '../../../index.html?raw'

describe('browser metadata', () => {
  it('uses the canonical Tianji accent for browser chrome', () => {
    const document = new DOMParser().parseFromString(html, 'text/html')

    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute('content')).toBe(
      '#5E6AD2',
    )
  })
})
