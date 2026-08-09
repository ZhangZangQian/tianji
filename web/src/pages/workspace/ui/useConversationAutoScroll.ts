import { useCallback, useLayoutEffect, useRef, type UIEvent } from 'react'

import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'

const BOTTOM_FOLLOW_THRESHOLD = 48

function countUserMessages(items: WorkspaceTimelineItem[]): number {
  return items.filter((item) => item.kind === 'message' && item.author === 'user').length
}

export function useConversationAutoScroll(items: WorkspaceTimelineItem[]) {
  const conversationRef = useRef<HTMLDivElement>(null)
  const pinnedToBottomRef = useRef(true)
  const previousUserMessageCountRef = useRef(0)
  const userMessageCount = countUserMessages(items)

  const onConversationScroll = useCallback((event: UIEvent<HTMLDivElement>) => {
    const container = event.currentTarget
    const distanceFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight
    pinnedToBottomRef.current = distanceFromBottom <= BOTTOM_FOLLOW_THRESHOLD
  }, [])

  useLayoutEffect(() => {
    const submittedUserMessage = userMessageCount > previousUserMessageCountRef.current
    previousUserMessageCountRef.current = userMessageCount
    if (items.length === 0) {
      pinnedToBottomRef.current = true
      return
    }

    const container = conversationRef.current
    if (!container || (!submittedUserMessage && !pinnedToBottomRef.current)) return
    container.scrollTop = container.scrollHeight
    pinnedToBottomRef.current = true
  }, [items, userMessageCount])

  return { conversationRef, onConversationScroll }
}
