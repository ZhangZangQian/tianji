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
        status="streaming"
        items={[
          {
            kind: 'message',
            position: null,
            id: 'user-1',
            author: 'user',
            text: 'Check clusters.',
            evidence: [],
          },
          {
            kind: 'reasoning',
            position: 1,
            id: 'reasoning-1',
            text: 'Inspect health signals.',
            evidence: [],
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
          {
            kind: 'message',
            position: 3,
            id: 'agent-1',
            author: 'agent',
            text: 'Both clusters are healthy.',
            evidence: [],
          },
        ]}
      />
    </AppProviders>,
  )

  const reasoning = getComputedStyle(element('.tj-reasoning'))
  const tool = getComputedStyle(element('.tj-tool-event'))
  const details = getComputedStyle(element('.tj-tool-event__details pre'))
  const evidence = getComputedStyle(element('.tj-inline-evidence'))
  const timeline = getComputedStyle(element('.ant-flex'))
  const message = getComputedStyle(element('.tj-ev'))
  const detailsLabel = getComputedStyle(element('.tj-tool-event__details h4'))
  const reasoningSummary = element('.tj-reasoning > summary')
  const toolSummary = element('.tj-tool-event__details > summary')

  expect(reasoning.borderLeftStyle).toBe('solid')
  expect(reasoning.backgroundColor).not.toBe('')
  expect(reasoning.borderLeftColor).toBe('var(--tianji-hair-2)')
  expect(reasoning.boxSizing).toBe('border-box')
  expect(reasoning.width).toBe('100%')
  expect(tool.boxSizing).toBe('border-box')
  expect(tool.width).toBe('100%')
  expect(details.maxHeight).not.toBe('none')
  expect(details.overflow).toBe('auto')
  expect(evidence.minWidth).toBe('0')
  expect(evidence.overflowWrap).toBe('anywhere')
  expect(evidence.borderTopStyle).toBe('solid')
  expect(evidence.borderTopWidth).toBe('1px')
  expect(detailsLabel.letterSpacing).toBe('0')
  expect(timeline.gap).toBe('6px')
  expect(message.paddingTop).toBe('10px')
  expect(message.paddingBottom).toBe('10px')

  reasoningSummary.focus()
  expect(getComputedStyle(reasoningSummary).outlineStyle).toBe('solid')
  expect(getComputedStyle(reasoningSummary).outlineWidth).toBe('2px')
  toolSummary.focus()
  expect(getComputedStyle(toolSummary).outlineStyle).toBe('solid')
  expect(getComputedStyle(toolSummary).outlineWidth).toBe('2px')
})
