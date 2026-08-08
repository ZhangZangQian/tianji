import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import i18n from '@/shared/i18n'
import { AppHeader } from './AppHeader'

const configuredDefaultToken = useAuthStore.getState().token

function renderHeader(path = '/workspace') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppHeader />
    </MemoryRouter>,
  )
}

afterEach(async () => {
  localStorage.clear()
  useAuthStore.getState().clearToken()
  document.documentElement.lang = 'en-US'
  await i18n.changeLanguage('en-US')
})

describe('AppHeader', () => {
  it('starts authenticated with the configured default token', () => {
    if (configuredDefaultToken) useAuthStore.getState().setToken(configuredDefaultToken)
    renderHeader()

    expect(configuredDefaultToken).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Authentication settings' })).toHaveTextContent(
      'Authenticated',
    )
  })

  it('renders title and readiness', () => {
    renderHeader()
    expect(screen.getByText('Agent workspace')).toBeInTheDocument()
    expect(screen.queryByText('API ready')).not.toBeInTheDocument()
  })

  it('switches to zh-CN and persists', async () => {
    const user = userEvent.setup()
    renderHeader()
    await user.click(screen.getByText('中文'))
    expect(localStorage.getItem('tianji.locale')).toBe('zh-CN')
    expect(document.documentElement.lang).toBe('zh-CN')
    expect(await screen.findByText('Agent 工作台')).toBeInTheDocument()
  })

  it('stores a bearer token through the protected authentication utility', async () => {
    const user = userEvent.setup()
    renderHeader()

    await user.click(screen.getByRole('button', { name: 'Authentication settings' }))
    const input = await screen.findByLabelText('Short-lived bearer token')
    expect(input).toHaveAttribute('type', 'password')
    expect(input).toHaveAttribute('autocomplete', 'off')

    await user.clear(input)
    await user.type(input, 'secret-token')

    expect(useAuthStore.getState().token).toBe('secret-token')
    expect(screen.getAllByText('Authenticated')).toHaveLength(2)
  })
})
