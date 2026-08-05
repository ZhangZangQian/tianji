import { Badge, Flex, Segmented, Tag, Typography } from 'antd'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useTranslation } from 'react-i18next'

import { useLocale } from '@/shared/i18n/hooks/useLocale'

export function AppHeader() {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { locale, changeLocale } = useLocale()
  return (
    <Flex align="center" justify="space-between" style={{ height: '100%', paddingInline: 24 }}>
      <Flex align="center" gap={10}>
        <Typography.Text strong>{t('header.appTitle')}</Typography.Text>
        <Tag color="blue">{t('header.pilot')}</Tag>
      </Flex>
      <Flex align="center" gap={16}>
        <Segmented
          size="small"
          value={locale}
          onChange={(value) => changeLocale(value as 'en-US' | 'zh-CN')}
          options={[
            { label: 'EN', value: 'en-US' },
            { label: '中文', value: 'zh-CN' },
          ]}
        />
        <Badge status="success" text={t('common.apiReady')} />
        <Typography.Text type="secondary">
          {authenticated ? t('common.authenticated') : t('common.noToken')}
        </Typography.Text>
      </Flex>
    </Flex>
  )
}
