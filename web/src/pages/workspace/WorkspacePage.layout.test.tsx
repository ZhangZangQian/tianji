/// <reference types="node" />

import { render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router'

import { AppShell } from '@/app/layout/AppShell'
import { AppProviders } from '@/app/providers'

import { WorkspacePage } from './WorkspacePage'

const workbenchCss = readFileSync(resolve(process.cwd(), 'src/app/theme/workbench.css'), 'utf8')
let stylesheet: HTMLStyleElement | null = null

afterEach(() => {
  stylesheet?.remove()
  stylesheet = null
})

function element(selector: string) {
  const match = document.querySelector<HTMLElement>(selector)
  expect(match, `Expected ${selector} to exist`).not.toBeNull()
  return match!
}

it('contains the workspace and gives vertical overflow to the conversation only', () => {
  stylesheet = document.createElement('style')
  stylesheet.textContent = workbenchCss
  document.head.append(stylesheet)
  expect(workbenchCss).toContain('.tj-app-shell')
  expect(stylesheet.sheet?.cssRules.length).toBeGreaterThan(0)

  render(
    <MemoryRouter>
      <AppProviders>
        <AppShell content={<WorkspacePage />} />
      </AppProviders>
    </MemoryRouter>,
  )

  const shell = element('.tj-app-shell')
  const mainShell = element('.tj-main-shell')
  const mainContent = element('.tj-main-content')
  const workspace = element('.tj-workspace')
  const inner = element('.tj-workspace__inner')
  const conversation = element('.tj-workspace__conversation')
  const composer = element('.tj-workspace__composer')
  const composerRow = element('.tj-cmd__row')
  const composerInput = element('.tj-cmd__row textarea')
  const composerFooter = element('.tj-cmd__foot')

  expect(getComputedStyle(shell).overflow).toBe('hidden')
  expect(getComputedStyle(mainShell).display).toBe('grid')
  expect(getComputedStyle(mainContent).minHeight).toBe('0')
  expect(getComputedStyle(workspace).height).toBe('100%')
  expect(getComputedStyle(workspace).overflow).toBe('hidden')
  expect(getComputedStyle(inner).display).toBe('grid')
  expect(getComputedStyle(inner).minHeight).toBe('0')
  expect(getComputedStyle(conversation).minHeight).toBe('0')
  expect(getComputedStyle(conversation).overflowY).toBe('auto')
  expect(getComputedStyle(composer).position).toBe('static')
  expect(getComputedStyle(composerRow).boxSizing).toBe('border-box')
  expect(getComputedStyle(composerInput).boxSizing).toBe('border-box')
  expect(getComputedStyle(composerFooter).boxSizing).toBe('border-box')
})
