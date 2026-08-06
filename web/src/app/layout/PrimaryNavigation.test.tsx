import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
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

  it('renders the translated app title only while expanded', () => {
    const { rerender } = renderNavigation()

    expect(screen.getByText('Intelligent Operations Agent')).toBeInTheDocument()

    rerender(
      <MemoryRouter initialEntries={['/approvals']}>
        <PrimaryNavigation collapsed onToggle={vi.fn()} />
      </MemoryRouter>,
    )

    expect(screen.queryByText('Intelligent Operations Agent')).not.toBeInTheDocument()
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
})
