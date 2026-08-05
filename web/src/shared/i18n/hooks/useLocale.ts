import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'

import { currentLocale, setLocale, type AppLocale } from '@/shared/i18n'

export function useLocale() {
  // useTranslation 让组件在语言切换时重渲染
  useTranslation()
  const locale = currentLocale()
  const changeLocale = useCallback((next: AppLocale) => void setLocale(next), [])
  return { locale, changeLocale }
}
