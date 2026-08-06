import { Flex, Segmented } from 'antd'
import { useTranslation } from 'react-i18next'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useLocale } from '@/shared/i18n/hooks/useLocale'

import styles from './AppHeader.module.css'

export function AppHeader() {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { locale, changeLocale } = useLocale()

  return (
    <Flex align="center" justify="space-between" className={styles.appHeader}>
      <span className={styles.appHeader__brand}>{t('header.appTitle')}</span>
      <Flex align="center" className={styles.appHeader__actions}>
        <span className={styles.appHeader__status}>
          <span className={styles.appHeader__statusDot} aria-hidden="true" />
          <span>
            {t('common.apiReady')}
            {authenticated && ` · ${t('common.authenticated')}`}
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
