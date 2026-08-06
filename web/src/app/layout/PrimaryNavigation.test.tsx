import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router'

import i18n from '@/shared/i18n'

import { PrimaryNavigation } from './PrimaryNavigation'
import styles from './PrimaryNavigation.module.css'

function renderNavigation({ collapsed = false, pendingApprovals = 0 } = {}) {
  return render(
    <MemoryRouter initialEntries={['/approvals']}>
      <PrimaryNavigation
        collapsed={collapsed}
        onToggle={vi.fn()}
        pendingApprovals={pendingApprovals}
      />
    </MemoryRouter>,
  )
}

describe('PrimaryNavigation', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en-US')
  })

  afterEach(async () => {
    await i18n.changeLanguage('en-US')
  })

  it('renders the translated app title only while expanded', () => {
    const { rerender } = renderNavigation()

    expect(screen.getByText('Tianji')).toBeInTheDocument()

    rerender(
      <MemoryRouter initialEntries={['/approvals']}>
        <PrimaryNavigation collapsed onToggle={vi.fn()} />
      </MemoryRouter>,
    )

    expect(screen.queryByText('Tianji')).not.toBeInTheDocument()
  })

  it('shows the pending approval count while expanded', () => {
    renderNavigation({ pendingApprovals: 3 })

    expect(screen.getByLabelText('3 Pending Approvals')).toHaveTextContent('3')
  })

  it('keeps a pending approval indicator while collapsed', () => {
    renderNavigation({ collapsed: true, pendingApprovals: 3 })

    const indicator = screen.getByRole('status', { name: '3 Pending Approvals' })

    expect(indicator).toHaveClass(styles['nav__badge--dot'])
    expect(indicator.closest('.ant-menu-title-content')).toBeNull()
  })

  it('localizes the navigation and toggle accessible names in Chinese', async () => {
    await i18n.changeLanguage('zh-CN')
    renderNavigation()

    expect(screen.getByRole('navigation', { name: 'Tianji 运维' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '收起' })).toBeInTheDocument()
    expect(screen.queryByLabelText(/navigation/i)).not.toBeInTheDocument()
  })
})
