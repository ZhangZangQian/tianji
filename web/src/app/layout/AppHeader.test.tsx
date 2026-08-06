import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import i18n from '@/shared/i18n'

import { AppHeader } from './AppHeader'
import styles from './AppHeader.module.css'

afterEach(async () => {
  useAuthStore.getState().clearToken()
  localStorage.clear()
  document.documentElement.lang = 'en-US'
  await i18n.changeLanguage('en-US')
})

describe('AppHeader', () => {
  it('renders title and readiness', () => {
    render(<AppHeader />)
    expect(screen.getByText('Intelligent Operations Agent')).toBeInTheDocument()
    expect(screen.getByText('API ready')).toBeInTheDocument()
    expect(screen.queryByText('Authenticated session')).not.toBeInTheDocument()
  })

  it('uses the modern brand and static status presentation', () => {
    render(<AppHeader />)

    expect(screen.getByText('Intelligent Operations Agent')).toHaveClass(styles.appHeader__brand)
    expect(screen.getByText('API ready').previousElementSibling).toHaveClass(styles.appHeader__statusDot)
  })

  it('shows the authenticated session suffix when a token is present', () => {
    useAuthStore.getState().setToken('opaque-token')

    render(<AppHeader />)

    expect(screen.getByText(/Authenticated session/)).toBeInTheDocument()
  })

  it('switches to zh-CN and persists', async () => {
    const user = userEvent.setup()
    render(<AppHeader />)
    await user.click(screen.getByText('中文'))
    expect(localStorage.getItem('tianji.locale')).toBe('zh-CN')
    expect(document.documentElement.lang).toBe('zh-CN')
    expect(await screen.findByText('智能运维 Agent')).toBeInTheDocument()
  })
})
