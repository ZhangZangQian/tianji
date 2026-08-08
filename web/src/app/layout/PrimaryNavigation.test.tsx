import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'

import i18n from '@/shared/i18n'

import { PrimaryNavigation } from './PrimaryNavigation'

function renderNav(props: Partial<Parameters<typeof PrimaryNavigation>[0]> = {}) {
  return render(
    <MemoryRouter>
      <PrimaryNavigation collapsed={false} onToggle={() => {}} pendingApprovals={0} {...props} />
    </MemoryRouter>,
  )
}

describe('PrimaryNavigation', () => {
  it('renders all six nav items with stroke icons (no antd glyph img roles)', () => {
    renderNav()
    const nav = screen.getByRole('navigation', { name: /primary/i })
    // Six links render
    expect(screen.getByRole('link', { name: 'Workspace' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Operations' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Approvals' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Incidents' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Administration' })).toBeInTheDocument()
    // Stroke icons are inline SVG with aria-hidden; no antd img-glyph roles leak in
    expect(nav.querySelectorAll('svg[aria-hidden="true"]').length).toBeGreaterThan(0)
    expect(nav.querySelectorAll('img').length).toBe(0)
  })

  it('hides the approvals badge when there are no pending decisions', () => {
    renderNav({ pendingApprovals: 0 })
    expect(screen.queryByLabelText(/pending approvals/i)).not.toBeInTheDocument()
  })

  it('renders an amber count badge on Approvals when pending > 0', () => {
    renderNav({ pendingApprovals: 3 })
    const badge = screen.getByLabelText(/3 pending approvals/i)
    expect(badge).toHaveTextContent('3')
  })

  it('renders the sider foot with pilot and version', () => {
    renderNav()
    const nav = screen.getByRole('navigation', { name: /primary/i })
    expect(nav).toHaveTextContent('pilot')
    expect(nav).toHaveTextContent('v0.1.0')
  })

  it('hides the foot when collapsed', () => {
    renderNav({ collapsed: true })
    const nav = screen.getByRole('navigation', { name: /primary/i })
    expect(nav).not.toHaveTextContent('v0.1.0')
  })

  it('exposes the collapse toggle labelled in the active locale', async () => {
    renderNav()
    expect(screen.getByRole('button', { name: /collapse navigation/i })).toBeInTheDocument()
    await i18n.changeLanguage('zh-CN')
    expect(screen.getByRole('button', { name: /收起 navigation/i })).toBeInTheDocument()
    await i18n.changeLanguage('en-US')
  })
})
