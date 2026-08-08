import { afterEach, describe, expect, it, vi } from 'vitest'

import { currentLocale, detectInitialLocale, setLocale } from '@/shared/i18n'
import enUS from './locales/en-US.json'
import zhCN from './locales/zh-CN.json'

const STORAGE_KEY = 'tianji.locale'

function flattenKeys(obj: Record<string, string>): string[] {
  return Object.keys(obj).sort()
}

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('locale detection', () => {
  it('reads persisted locale first', () => {
    localStorage.setItem(STORAGE_KEY, 'zh-CN')
    expect(detectInitialLocale()).toBe('zh-CN')
  })

  it('falls back to navigator.language zh prefix', () => {
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('zh-CN')
    expect(detectInitialLocale()).toBe('zh-CN')
  })

  it('defaults to en-US for non-zh languages', () => {
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('fr-FR')
    expect(detectInitialLocale()).toBe('en-US')
  })
})

describe('setLocale', () => {
  it('persists and applies to document lang', async () => {
    await setLocale('zh-CN')
    expect(localStorage.getItem(STORAGE_KEY)).toBe('zh-CN')
    expect(document.documentElement.lang).toBe('zh-CN')
    expect(currentLocale()).toBe('zh-CN')
  })

  it('switches back to en-US', async () => {
    await setLocale('en-US')
    expect(document.documentElement.lang).toBe('en-US')
  })
})

describe('catalog parity', () => {
  it('zh-CN.json has exactly the same keys as en-US.json', () => {
    expect(flattenKeys(zhCN)).toEqual(flattenKeys(enUS))
  })
})

describe('workspace keys', () => {
  it('workspace keys translated', () => {
    expect(zhCN['workspace.send']).toBe('发送')
  })

  it('semantic timeline keys are complete in English and Chinese', () => {
    expect(
      [
        'workspace.thinking',
        'workspace.toolRunning',
        'workspace.toolCompleted',
        'workspace.toolArguments',
        'workspace.toolResult',
        'workspace.toolDetails',
      ].map((key) => [enUS[key as keyof typeof enUS], zhCN[key as keyof typeof zhCN]]),
    ).toEqual([
      ['Thinking', '思考过程'],
      ['Running', '运行中'],
      ['Completed', '已完成'],
      ['Arguments', '参数'],
      ['Result', '结果'],
      ['Details', '详情'],
    ])
  })
})

describe('navigation labels', () => {
  it('navigation labels translated', () => {
    expect(zhCN['nav.workspace']).toBe('工作台')
    expect(enUS['nav.workspace']).toBe('Workspace')
  })
})

describe('admin keys', () => {
  it('admin title translated', () => {
    expect(zhCN['admin.title']).toBe('管理')
    expect(enUS['admin.title']).toBe('Administration')
  })
})
