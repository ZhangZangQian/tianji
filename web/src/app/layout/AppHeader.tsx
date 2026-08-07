import { LockOutlined } from '@ant-design/icons'
import { Button, Input, Popover, Segmented } from 'antd'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useLocale } from '@/shared/i18n/hooks/useLocale'

const titleKeys: Record<string, string> = {
  '/workspace': 'workspace.agentWorkspace',
  '/sessions': 'pages.sessions.title',
  '/operations': 'pages.operations.title',
  '/approvals': 'pages.approvals.title',
  '/incidents': 'pages.incidents.title',
  '/admin': 'admin.title',
}

export function AppHeader() {
  const { t } = useTranslation()
  const location = useLocation()
  const token = useAuthStore((state) => state.token)
  const setToken = useAuthStore((state) => state.setToken)
  const clearToken = useAuthStore((state) => state.clearToken)
  const { locale, changeLocale } = useLocale()
  const titleKey = titleKeys[location.pathname] ?? 'header.appTitle'
  const authenticated = Boolean(token)

  const authenticationContent = (
    <div className="tj-auth-panel">
      <label htmlFor="header-bearer-token">{t('workspace.bearerToken')}</label>
      <Input.Password
        id="header-bearer-token"
        aria-label={t('workspace.bearerToken')}
        autoComplete="off"
        value={token ?? ''}
        placeholder={t('workspace.tokenPlaceholder')}
        onChange={(event) => {
          const value = event.target.value
          if (value) setToken(value)
          else clearToken()
        }}
      />
      <span className={`tj-auth-panel__state${authenticated ? ' is-authenticated' : ''}`}>
        {authenticated ? t('header.authenticated') : t('common.noToken')}
      </span>
    </div>
  )

  return (
    <div className="tj-topbar__inner">
      <p className="tj-topbar__title">{t(titleKey)}</p>
      <div className="tj-topbar__actions">
        <Segmented
          size="small"
          value={locale}
          onChange={(value) => changeLocale(value as 'en-US' | 'zh-CN')}
          options={[
            { label: 'EN', value: 'en-US' },
            { label: '中文', value: 'zh-CN' },
          ]}
        />
        <Popover content={authenticationContent} trigger="click" placement="bottomRight">
          <Button
            className={`tj-auth-trigger${authenticated ? ' is-authenticated' : ''}`}
            type="text"
            aria-label={t('header.authSettings')}
            icon={<LockOutlined />}
          >
            <span className="tj-auth-trigger__label">
              {authenticated ? t('header.authenticated') : t('header.signIn')}
            </span>
          </Button>
        </Popover>
      </div>
    </div>
  )
}
