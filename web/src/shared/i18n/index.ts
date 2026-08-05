import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

import enUS from './locales/en-US.json'
import zhCN from './locales/zh-CN.json'

export const STORAGE_KEY = 'tianji.locale'

const SUPPORTED = new Set(['en-US', 'zh-CN'])

export type AppLocale = 'en-US' | 'zh-CN'

function isSupported(value: string | null): value is AppLocale {
  return value !== null && SUPPORTED.has(value)
}

export function detectInitialLocale(): AppLocale {
  const stored = localStorage.getItem(STORAGE_KEY)
  if (isSupported(stored)) return stored
  const navigatorLanguage = (navigator.language ?? 'en-US').toLowerCase()
  return navigatorLanguage.startsWith('zh') ? 'zh-CN' : 'en-US'
}

export function currentLocale(): AppLocale {
  return i18n.language === 'zh-CN' ? 'zh-CN' : 'en-US'
}

export function applyInitialLocale(): void {
  document.documentElement.lang = currentLocale()
}

export async function setLocale(locale: AppLocale): Promise<void> {
  localStorage.setItem(STORAGE_KEY, locale)
  document.documentElement.lang = locale
  await i18n.changeLanguage(locale)
}

void i18n.use(initReactI18next).init({
  resources: {
    'en-US': { translation: enUS },
    'zh-CN': { translation: zhCN },
  },
  lng: detectInitialLocale(),
  fallbackLng: 'en-US',
  interpolation: { escapeValue: false },
})

applyInitialLocale()

export default i18n
