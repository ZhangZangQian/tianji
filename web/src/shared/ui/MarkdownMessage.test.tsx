import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { MarkdownMessage } from './MarkdownMessage'

describe('MarkdownMessage', () => {
  it('renders bold and inline code as elements', () => {
    render(<MarkdownMessage text={'**deploy** and `kubectl get pods`'} />)
    const strong = screen.getByText('deploy').closest('strong')
    expect(strong).not.toBeNull()
    const code = screen.getByText('kubectl get pods').closest('code')
    expect(code).not.toBeNull()
  })

  it('renders a GFM table', () => {
    render(<MarkdownMessage text={'| A | B |\n|---|---|\n| 1 | 2 |'} />)
    expect(document.querySelector('table')).not.toBeNull()
    expect(document.querySelector('tbody')?.textContent).toContain('1')
  })

  it('renders GFM task lists', () => {
    render(<MarkdownMessage text={'- [x] done\n- [ ] todo'} />)
    expect(document.querySelector('input[type="checkbox"]')).not.toBeNull()
  })

  it('adds highlight.js classes to fenced code blocks', () => {
    render(<MarkdownMessage text={'```js\nconsole.log("hi")\n```'} />)
    const highlighted = document.querySelector('code.hljs')
    expect(highlighted).not.toBeNull()
    expect(highlighted?.textContent).toContain('console.log')
  })

  it('escapes raw HTML instead of executing it', () => {
    render(<MarkdownMessage text={'<img src=x onerror="alert(1)">'} />)
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('[onerror]')).toBeNull()
    expect(screen.getByText(/<img src=x onerror="alert\(1\)">/)).not.toBeNull()
  })

  it('does not render javascript: links as clickable hrefs', () => {
    render(<MarkdownMessage text={'[x](javascript:alert(1))'} />)
    expect(document.querySelector('a[href^="javascript:"]')).toBeNull()
  })
})
