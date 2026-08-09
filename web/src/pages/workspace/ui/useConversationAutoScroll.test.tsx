import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'

import { useConversationAutoScroll } from './useConversationAutoScroll'

function Harness({ items }: { items: WorkspaceTimelineItem[] }) {
  const { conversationRef, onConversationScroll } = useConversationAutoScroll(items)
  return <div data-testid="conversation" ref={conversationRef} onScroll={onConversationScroll} />
}

function setScrollMetrics(
  element: HTMLElement,
  values: { scrollHeight: number; clientHeight: number; scrollTop: number },
) {
  Object.defineProperty(element, 'scrollHeight', { configurable: true, value: values.scrollHeight })
  Object.defineProperty(element, 'clientHeight', { configurable: true, value: values.clientHeight })
  element.scrollTop = values.scrollTop
}

const agentMessage = (text: string): WorkspaceTimelineItem => ({
  kind: 'message',
  position: 1,
  id: 'agent-1',
  author: 'agent',
  text,
  evidence: [],
})

const userMessage = (): WorkspaceTimelineItem => ({
  kind: 'message',
  position: null,
  id: 'user-1',
  author: 'user',
  text: 'Check health',
  evidence: [],
})

describe('useConversationAutoScroll', () => {
  it('keeps new Agent content visible while pinned to the bottom', () => {
    const { getByTestId, rerender } = render(<Harness items={[]} />)
    const conversation = getByTestId('conversation')
    setScrollMetrics(conversation, { scrollHeight: 1000, clientHeight: 400, scrollTop: 600 })

    rerender(<Harness items={[agentMessage('A')]} />)

    expect(conversation.scrollTop).toBe(1000)
  })

  it('preserves history position when the operator scrolls more than 48px upward', () => {
    const { getByTestId, rerender } = render(<Harness items={[agentMessage('A')]} />)
    const conversation = getByTestId('conversation')
    setScrollMetrics(conversation, { scrollHeight: 1000, clientHeight: 400, scrollTop: 500 })
    fireEvent.scroll(conversation)

    rerender(<Harness items={[agentMessage('AB')]} />)

    expect(conversation.scrollTop).toBe(500)
  })

  it('forces the bottom when a new user message is submitted', () => {
    const initial = [agentMessage('A')]
    const { getByTestId, rerender } = render(<Harness items={initial} />)
    const conversation = getByTestId('conversation')
    setScrollMetrics(conversation, { scrollHeight: 1000, clientHeight: 400, scrollTop: 400 })
    fireEvent.scroll(conversation)

    rerender(<Harness items={[...initial, userMessage()]} />)

    expect(conversation.scrollTop).toBe(1000)
  })

  it('resumes following after the operator returns within 48px of the bottom', () => {
    const initial = [agentMessage('A')]
    const { getByTestId, rerender } = render(<Harness items={initial} />)
    const conversation = getByTestId('conversation')
    setScrollMetrics(conversation, { scrollHeight: 1000, clientHeight: 400, scrollTop: 560 })
    fireEvent.scroll(conversation)
    setScrollMetrics(conversation, { scrollHeight: 1100, clientHeight: 400, scrollTop: 560 })

    rerender(<Harness items={[agentMessage('AB')]} />)

    expect(conversation.scrollTop).toBe(1100)
  })
})
