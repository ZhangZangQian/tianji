# Workspace Reasoning Collapse and Message Follow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically collapse completed workspace reasoning while keeping streaming messages visible only when the operator is following the bottom or has just submitted a message.

**Architecture:** Keep reasoning completion as presentation-derived state: `MessageTimeline` combines ordered turn content with `WorkspaceStatus`, while `ReasoningBlock` performs a one-time active-to-complete close without overriding later user toggles. Add a focused `useConversationAutoScroll` hook owned by the workspace conversation container; it tracks whether the operator is within 48px of the bottom and forces scrolling only for newly submitted user messages.

**Tech Stack:** React 19, TypeScript 5.9, Ant Design 6, Testing Library, Vitest, Vite

## Global Constraints

- Do not modify backend events, SSE payloads, reducer event semantics, or `WorkspaceReasoning` storage types.
- Active reasoning is open by default; completed reasoning is closed by default.
- A later non-empty Agent message or tool call completes preceding reasoning in that Agent turn.
- Empty trailing Agent placeholders do not complete reasoning.
- `streaming` and `reconnecting` are the only statuses that can keep trailing reasoning active.
- User toggles persist while the `active` value is unchanged.
- The bottom-follow threshold is exactly 48 CSS pixels.
- Incoming Agent content must not move a conversation that the operator scrolled more than 48px from the bottom.
- A newly submitted user message always scrolls to the bottom.
- Use immediate `scrollTop` assignment; do not add smooth scrolling or a DOM mutation observer.
- Preserve native `details`/`summary` accessibility and the existing polite live region.

---

### Task 1: Collapse reasoning when its active phase completes

**Files:**
- Create: `web/src/pages/workspace/ui/ReasoningBlock.test.tsx`
- Modify: `web/src/pages/workspace/ui/ReasoningBlock.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx`

**Interfaces:**
- Consumes: `WorkspaceTimelineItem[]`, `WorkspaceStatus`, existing Agent-turn grouping, native `<details>` toggle events.
- Produces: `ReasoningBlock({ reasoning, active }): JSX.Element` and `MessageTimeline({ items, status, onSuggestion }): JSX.Element`.

- [ ] **Step 1: Write failing ReasoningBlock transition tests**

Create `ReasoningBlock.test.tsx` with a literal reasoning fixture and tests that name the user-visible regressions:

```tsx
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import '@/shared/i18n'

import { ReasoningBlock } from './ReasoningBlock'

const reasoning = {
  kind: 'reasoning' as const,
  position: 1,
  id: 'reasoning-1',
  text: 'Inspect cluster health.',
  evidence: [],
}

describe('ReasoningBlock', () => {
  it('closes once when active reasoning becomes complete', () => {
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active />)
    const details = container.querySelector('details')
    expect(details).toHaveAttribute('open')

    rerender(<ReasoningBlock reasoning={reasoning} active={false} />)

    expect(details).not.toHaveAttribute('open')
  })

  it('preserves a manual close while active reasoning text streams', async () => {
    const user = userEvent.setup()
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active />)
    const details = container.querySelector('details')

    await user.click(screen.getByText('Thinking'))
    rerender(<ReasoningBlock reasoning={{ ...reasoning, text: 'Inspect cluster health and logs.' }} active />)

    expect(details).not.toHaveAttribute('open')
  })

  it('preserves a manual reopen after reasoning completed', async () => {
    const user = userEvent.setup()
    const { container, rerender } = render(<ReasoningBlock reasoning={reasoning} active={false} />)
    const details = container.querySelector('details')

    await user.click(screen.getByText('Thinking'))
    rerender(<ReasoningBlock reasoning={{ ...reasoning, evidence: ['evidence:health'] }} active={false} />)

    expect(details).toHaveAttribute('open')
  })
})
```

The first test catches a missing active-to-complete close. The second and third catch effects that reset user choices on every content render.

- [ ] **Step 2: Run the ReasoningBlock tests and verify RED**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/ReasoningBlock.test.tsx
```

Expected: FAIL because `ReasoningBlock` does not accept `active` and always initializes open.

- [ ] **Step 3: Implement transition-based ReasoningBlock state**

Update `ReasoningBlock.tsx` to import `useEffect`, `useRef`, and `useState`, accept the new prop, initialize from it, and close only on the `true -> false` transition:

```tsx
export function ReasoningBlock({
  reasoning,
  active,
}: {
  reasoning: WorkspaceReasoning
  active: boolean
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(active)
  const previousActiveRef = useRef(active)

  useEffect(() => {
    const wasActive = previousActiveRef.current
    previousActiveRef.current = active
    if (wasActive && !active) setOpen(false)
  }, [active])

  return (
    // keep the existing controlled details, summary, content, and onToggle markup
  )
}
```

Do not reopen when `active` remains true and do not close again when it remains false.

- [ ] **Step 4: Run the ReasoningBlock tests and verify GREEN**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/ReasoningBlock.test.tsx
```

Expected: 3 tests PASS.

- [ ] **Step 5: Write failing MessageTimeline completion-inference tests**

Update `MessageTimeline.test.tsx` imports to include `type WorkspaceStatus` if a typed render helper is used. Add a helper that always supplies status:

```tsx
function renderTimeline(
  items: Parameters<typeof MessageTimeline>[0]['items'],
  status: WorkspaceStatus = 'idle',
) {
  return render(<MessageTimeline items={items} status={status} />)
}
```

Add focused tests using direct-child `details` state rather than reasoning text visibility:

```tsx
it('keeps trailing reasoning open while only an empty Agent placeholder follows', () => {
  const { container } = renderTimeline([
    { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
    { kind: 'message', position: null, id: 'agent-after-reasoning-1', author: 'agent', text: '', evidence: [] },
  ], 'streaming')

  expect(container.querySelector('.tj-reasoning')).toHaveAttribute('open')
})

it.each([
  {
    name: 'a non-empty Agent message',
    later: { kind: 'message' as const, position: 2, id: 'agent-2', author: 'agent' as const, text: 'Answer.', evidence: [] },
  },
  {
    name: 'a tool call',
    later: { kind: 'tool-call' as const, position: 2, callId: 'call-2', toolName: 'inspect', status: 'completed' as const, evidence: [] },
  },
])('closes reasoning when $name follows in the Agent turn', ({ later }) => {
  const { container } = renderTimeline([
    { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
    later,
  ], 'streaming')

  expect(container.querySelector('.tj-reasoning')).not.toHaveAttribute('open')
})

it.each(['waiting-approval', 'completed', 'failed', 'cancelled'] satisfies WorkspaceStatus[])(
  'closes trailing reasoning when workspace status becomes %s',
  (status) => {
    const { container } = renderTimeline([
      { kind: 'reasoning', position: 1, id: 'reasoning-1', text: 'Inspect.', evidence: [] },
      { kind: 'message', position: null, id: 'agent-after-reasoning-1', author: 'agent', text: '', evidence: [] },
    ], status)

    expect(container.querySelector('.tj-reasoning')).not.toHaveAttribute('open')
  },
)
```

Update existing direct `MessageTimeline` renders to pass a literal status appropriate to the fixture. Use `streaming` for the semantic-event test and `idle` for empty/static message tests.

- [ ] **Step 6: Run the MessageTimeline tests and verify RED**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx
```

Expected: FAIL because `MessageTimeline` has no status prop and `ReasoningBlock` is not given an active value.

- [ ] **Step 7: Derive active reasoning from turn content and workspace status**

In `MessageTimeline.tsx`:

1. Import `WorkspaceStatus` with `WorkspaceTimelineItem`.
2. Require `status: WorkspaceStatus` in the component props.
3. Add these focused helpers near `groupTimelineIntoTurns`:

```tsx
const ACTIVE_REASONING_STATUSES = new Set<WorkspaceStatus>(['streaming', 'reconnecting'])

function isSubstantiveAgentItem(item: VisibleTimelineItem): boolean {
  return item.kind === 'tool-call' || (item.kind === 'message' && item.text.length > 0)
}

function isReasoningActive(
  items: VisibleTimelineItem[],
  index: number,
  status: WorkspaceStatus,
): boolean {
  return (
    ACTIVE_REASONING_STATUSES.has(status) &&
    !items.slice(index + 1).some(isSubstantiveAgentItem)
  )
}
```

Map Agent-turn items with their index and pass the derived prop:

```tsx
{turn.items.map((item, index) => {
  if (item.kind === 'reasoning') {
    return (
      <ReasoningBlock
        key={item.id}
        reasoning={item}
        active={isReasoningActive(turn.items, index, status)}
      />
    )
  }
  // preserve existing tool and message branches
})}
```

In `WorkspacePage.tsx`, pass `status={state.status}` to `MessageTimeline`. Update `SemanticTimeline.layout.test.tsx` to pass `status="streaming"` so its reasoning fixture remains expanded for layout assertions.

- [ ] **Step 8: Run reasoning and timeline tests and verify GREEN**

Run:

```bash
cd web && npm test -- --run \
  src/pages/workspace/ui/ReasoningBlock.test.tsx \
  src/pages/workspace/ui/MessageTimeline.test.tsx \
  src/pages/workspace/ui/SemanticTimeline.layout.test.tsx \
  src/pages/workspace/WorkspacePage.test.tsx
```

Expected: all selected tests PASS with no React warnings.

- [ ] **Step 9: Commit the reasoning behavior**

```bash
git add \
  web/src/pages/workspace/ui/ReasoningBlock.test.tsx \
  web/src/pages/workspace/ui/ReasoningBlock.tsx \
  web/src/pages/workspace/ui/MessageTimeline.test.tsx \
  web/src/pages/workspace/ui/MessageTimeline.tsx \
  web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx \
  web/src/pages/workspace/WorkspacePage.tsx
git commit -m "feat: collapse completed workspace reasoning"
```

---

### Task 2: Follow new messages without interrupting history review

**Files:**
- Create: `web/src/pages/workspace/ui/useConversationAutoScroll.ts`
- Create: `web/src/pages/workspace/ui/useConversationAutoScroll.test.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`

**Interfaces:**
- Consumes: `WorkspaceTimelineItem[]`, the `.tj-workspace__conversation` scroll element, React scroll events.
- Produces: `useConversationAutoScroll(items)` returning `{ conversationRef, onConversationScroll }`.

- [ ] **Step 1: Write the failing auto-scroll hook tests**

Create `useConversationAutoScroll.test.tsx` with a real hook harness:

```tsx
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
```

Add these tests with literal scroll positions:

```tsx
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
```

The second test fails if incoming content always forces the bottom. The third fails if the hook respects pinned state even for a newly submitted user message. The fourth fixes the pin decision at the time of the user's scroll: use a scroll state whose distance is 40px before increasing `scrollHeight` for the new content.

- [ ] **Step 2: Run the hook tests and verify RED**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/useConversationAutoScroll.test.tsx
```

Expected: FAIL because the hook module does not exist.

- [ ] **Step 3: Implement the auto-scroll hook**

Create `useConversationAutoScroll.ts`:

```tsx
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
```

Do not read `scrollHeight` inside the layout effect to decide whether the operator was pinned; content growth has already changed it. The scroll handler's ref preserves the pre-update decision.

- [ ] **Step 4: Run the hook tests and verify GREEN**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/useConversationAutoScroll.test.tsx
```

Expected: all hook tests PASS.

- [ ] **Step 5: Integrate the hook with WorkspacePage**

Import and call the hook after workspace state initialization:

```tsx
import { useConversationAutoScroll } from './ui/useConversationAutoScroll'

const { conversationRef, onConversationScroll } = useConversationAutoScroll(state.timeline)
```

Attach it only to the existing conversation scroll owner:

```tsx
<div
  className="tj-workspace__conversation"
  ref={conversationRef}
  onScroll={onConversationScroll}
>
  <MessageTimeline
    items={state.timeline}
    status={state.status}
    onSuggestion={applySuggestion}
  />
</div>
```

Do not add scroll behavior to `MessageTimeline`, the page root, or the browser window.

- [ ] **Step 6: Run workspace and hook tests**

Run:

```bash
cd web && npm test -- --run \
  src/pages/workspace/ui/useConversationAutoScroll.test.tsx \
  src/pages/workspace/WorkspacePage.test.tsx
```

Expected: all selected tests PASS without `act` warnings.

- [ ] **Step 7: Commit the scroll-follow behavior**

```bash
git add \
  web/src/pages/workspace/ui/useConversationAutoScroll.test.tsx \
  web/src/pages/workspace/ui/useConversationAutoScroll.ts \
  web/src/pages/workspace/WorkspacePage.tsx
git commit -m "feat: follow new workspace messages"
```

---

### Task 3: Complete automation and browser interaction QA

**Files:**
- Verify: all modified frontend files from Tasks 1 and 2
- Modify only if QA reveals a demonstrated defect; add a failing automated test before any correction.

**Interfaces:**
- Consumes: completed reasoning behavior, scroll-follow hook, local Vite workbench, deterministic mock SSE stream.
- Produces: verified desktop and mobile behavior with no new console errors.

- [ ] **Step 1: Run complete frontend automation**

Run:

```bash
cd web && npm test
cd web && npm run typecheck
cd web && npm run lint
cd web && npm run build
```

Expected: all commands exit 0. The current baseline is 31 test files and 155 tests before adding this feature's tests.

- [ ] **Step 2: Run whitespace and repository checks**

Run:

```bash
git diff --check
git status --short --branch
```

Expected: no whitespace errors and only intentional feature files or commits.

- [ ] **Step 3: Serve deterministic streaming fixtures**

Start Vite at `http://127.0.0.1:5173/workspace` and a temporary API fixture at port 8000. The fixture must emit, in order:

1. `run_started`;
2. at least two `reasoning_delta` events for the same block;
3. a `message_delta` that completes the reasoning;
4. enough later message deltas or tool events to make the conversation container scroll;
5. `run_finished`.

Use only disposable fixture files outside the repository and stop both processes after QA.

- [ ] **Step 4: Verify reasoning behavior in the browser**

At a desktop viewport around 1440x900:

1. Submit a message and confirm the active reasoning block is expanded.
2. Manually close it during reasoning and confirm the next reasoning delta does not reopen it.
3. Run again without manually closing; confirm the first later message/tool content automatically closes it.
4. Manually reopen the completed block and confirm later message deltas do not close it again.
5. Confirm summary remains keyboard-operable and focus is not moved by automatic collapse.

- [ ] **Step 5: Verify scroll-follow behavior in the browser**

At desktop and 390px mobile viewports:

1. While at the bottom, confirm streamed content stays visible.
2. Scroll upward by more than 48px and confirm new Agent content does not move the viewport.
3. Return within 48px of the bottom and confirm following resumes on the next update.
4. Scroll upward again, submit a new user message, and confirm the conversation moves to the bottom.
5. Confirm no horizontal overflow, no scroll animation backlog, and no new console errors.

- [ ] **Step 6: Correct only demonstrated defects with TDD**

If browser QA finds a defect, first add the smallest failing test to the owning test file, run it to observe the expected failure, make the minimal correction, and rerun the focused and complete automation. If QA is clean, do not change code.

- [ ] **Step 7: Verify commit history and finish the branch**

Run:

```bash
git log --oneline --max-count=5
git status --short --branch
```

Expected: the design commit plus the two implementation commits, with a clean worktree. Then invoke `superpowers:verification-before-completion` followed by `superpowers:finishing-a-development-branch` and present the integration choices to the user.
