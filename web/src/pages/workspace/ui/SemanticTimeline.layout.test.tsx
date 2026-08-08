/// <reference types="node" />

import { render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, expect, it } from 'vitest'

import { AppProviders } from '@/app/providers'

import { MessageTimeline } from './MessageTimeline'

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

it('keeps reasoning, tools, details, and evidence inside the conversation width', () => {
  stylesheet = document.createElement('style')
  stylesheet.textContent = workbenchCss
  document.head.append(stylesheet)

  render(
    <AppProviders>
      <MessageTimeline
        items={[
          {
            kind: 'reasoning',
            position: 1,
            id: 'reasoning-1',
            text: 'Inspect health signals.',
          },
          {
            kind: 'tool-call',
            position: 2,
            callId: 'call-1',
            toolName: 'discover',
            status: 'completed',
            arguments: { kind: 'cluster' },
            result: { summary: 'healthy', detail: 'x'.repeat(200) },
            evidence: [`evidence:${'long-reference-'.repeat(20)}`],
          },
        ]}
      />
    </AppProviders>,
  )

  const reasoning = getComputedStyle(element('.tj-reasoning'))
  const tool = getComputedStyle(element('.tj-tool-event'))
  const details = getComputedStyle(element('.tj-tool-event__details pre'))
  const evidence = getComputedStyle(element('.tj-inline-evidence'))

  expect(reasoning.borderLeftStyle).toBe('solid')
  expect(reasoning.backgroundColor).not.toBe('')
  expect(reasoning.boxSizing).toBe('border-box')
  expect(reasoning.width).toBe('100%')
  expect(tool.boxSizing).toBe('border-box')
  expect(tool.width).toBe('100%')
  expect(details.maxHeight).not.toBe('none')
  expect(details.overflow).toBe('auto')
  expect(evidence.minWidth).toBe('0')
  expect(evidence.overflowWrap).toBe('anywhere')
})
