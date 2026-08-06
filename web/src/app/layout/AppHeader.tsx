import { Flex, Segmented, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useLocale } from '@/shared/i18n/hooks/useLocale'

export function AppHeader() {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { locale, changeLocale } = useLocale()
  return (
    <Flex align="center" justify="space-between" style={{ height: '100%', paddingInline: 20 }}>
      <Flex align="baseline" gap={10}>
        <Typography.Text className="tj-topbar__title" strong>
          {t('header.appTitle')}
        </Typography.Text>
        <Typography.Text style={{ fontFamily: 'var(--tianji-mono)', fontSize: 11, color: 'var(--tianji-ink-3)' }}>
          v0.1.0 · pilot
        </Typography.Text>
      </Flex>
      <Flex align="center" gap={14}>
        <span className="tj-beam" title="API ready">
          <span className="tj-beam__dot" />
          <span>
            {t('common.apiReady')}
            {authenticated && <span className="tj-beam__count"> · {t('common.authenticated')}</span>}
          </span>
        </span>
        <Segmented
          size="small"
          value={locale}
          onChange={(value) => changeLocale(value as 'en-US' | 'zh-CN')}
          options={[
            { label: 'EN', value: 'en-US' },
            { label: '中文', value: 'zh-CN' },
          ]}
        />
      </Flex>
    </Flex>
  )
}
