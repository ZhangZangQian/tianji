# Workspace Semantic Event Timeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Display provider-exposed reasoning, Agent text segments, tool calls, tool results, and evidence in their semantic event order inside the Workspace conversation.

**Architecture:** Add a presentation-safe `reasoning_delta` backend event from LangChain standard content blocks. Evolve the frontend reducer into an insertion-ordered semantic timeline whose contiguous same-kind chunks merge, whose tool cards update in place by `callId`, and whose evidence belongs to the message or tool that produced it.

**Tech Stack:** Python 3.12+, Pydantic, LangChain 1.3, FastAPI SSE, React 19, TypeScript 5.9, Ant Design 6, Vitest 4, Testing Library

## Global Constraints

- Preserve SSE reconnect and event-position deduplication behavior.
- Do not expose provider signatures, encrypted reasoning, IDs, or `extras` metadata.
- Do not infer or reconstruct hidden chain-of-thought; emit only explicit standardized reasoning text.
- Preserve reducer insertion order as visible timeline order.
- Tool completion updates the proposal card in place and never appends a duplicate completion row.
- Approval rendering remains outside this change.
- Remove the Workspace bottom evidence strip; evidence renders with its semantic owner.
- Keep reasoning and tool UI compact within the existing conversation-only scroll region.

---

### Task 1: Emit Presentation-Safe Reasoning Events

**Files:**
- Modify: `src/tianji_ops_agent/agent/events.py`
- Modify: `src/tianji_ops_agent/agent/runtime.py`
- Modify: `tests/unit/agent/test_runtime_chat.py`
- Modify: `tests/integration/api/test_sse.py`

**Interfaces:**
- Consumes: `AIMessage.content_blocks`, including standard blocks `{ "type": "reasoning", "reasoning": str }` and `{ "type": "text", "text": str }`
- Produces: `ReasoningDelta(type="reasoning_delta", text=str)` and existing `MessageDelta` events in content-block order

- [ ] **Step 1: Write a failing runtime ordering and metadata test**

Add `ReasoningDelta` to the test imports only after the production type exists. First add a runtime test using an `AIMessage` with standard reasoning and text content blocks:

```python
async def test_reasoning_and_text_blocks_emit_in_presentation_order(tmp_path: Path) -> None:
    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content=[
                        {
                            "type": "reasoning",
                            "reasoning": "Check cluster health.",
                            "extras": {"signature": "must-not-leak"},
                        },
                        {"type": "text", "text": "Both clusters are healthy."},
                    ]
                ),
            )
        )
    )

    events = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-reasoning"), TextInput(text="check clusters")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "reasoning_delta",
        "message_delta",
        "run_finished",
    ]
    assert events[1].model_dump() == {
        "type": "reasoning_delta",
        "text": "Check cluster health.",
    }
    assert "must-not-leak" not in json.dumps(events[1].model_dump())
```

- [ ] **Step 2: Run the runtime test and verify RED**

Run: `uv run pytest tests/unit/agent/test_runtime_chat.py -k reasoning_and_text_blocks -v`

Expected: FAIL because there is no `ReasoningDelta` event and `_message_text` ignores reasoning blocks.

- [ ] **Step 3: Add the event type**

In `agent/events.py`, add:

```python
class ReasoningDelta(AgentEvent):
    type: Literal["reasoning_delta"] = "reasoning_delta"
    text: str
```

Do not add provider metadata fields.

- [ ] **Step 4: Translate standardized content blocks in order**

Replace the single `_message_text(message)` call with an event-producing helper:

```python
def _message_content_events(message: AIMessage) -> list[AgentEvent]:
    events: list[AgentEvent] = []
    for block in message.content_blocks:
        if not isinstance(block, Mapping):
            continue
        if block.get("type") == "reasoning":
            reasoning = block.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                events.append(ReasoningDelta(text=reasoning))
        elif block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                events.append(MessageDelta(text=text))
    return events
```

Use `events = _message_content_events(message)` at the start of the `AIMessage` branch, then retain the existing tool-call accumulation and proposal logic. Remove `_message_text` after all callers are gone.

- [ ] **Step 5: Run the runtime tests and verify GREEN**

Run: `uv run pytest tests/unit/agent/test_runtime_chat.py -v`

Expected: PASS, including existing plain-text and tool-call streaming cases.

- [ ] **Step 6: Add an SSE contract regression**

In `test_sse.py`, create a small runtime that yields `RunStarted`, `ReasoningDelta`, `MessageDelta`, and `RunFinished`. Assert `_parse_sse(response.text)` retains `reasoning_delta` before `message_delta` and that the reasoning payload contains only `type`, `text`, and the SSE `id` added by the test parser.

- [ ] **Step 7: Run the SSE regression**

Run: `uv run pytest tests/integration/api/test_sse.py -v`

Expected: PASS.

- [ ] **Step 8: Commit the backend event contract**

```bash
git add src/tianji_ops_agent/agent/events.py src/tianji_ops_agent/agent/runtime.py tests/unit/agent/test_runtime_chat.py tests/integration/api/test_sse.py
git commit -m "feat: stream presentation-safe reasoning"
```

### Task 2: Build an Insertion-Ordered Semantic Reducer

**Files:**
- Modify: `web/src/entities/agent-event/model/types.ts`
- Modify: `web/src/entities/agent-event/model/workspace-reducer.ts`
- Modify: `web/src/entities/agent-event/model/workspace-reducer.test.ts`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`

**Interfaces:**
- Consumes: `reasoning_delta`, `message_delta`, `tool_call_proposed`, `tool_call_completed`, and terminal Agent events
- Produces: `WorkspaceTimelineItem[]` ordered as semantic segments, with item-owned `evidence: string[]`

- [ ] **Step 1: Write failing reducer tests for the full semantic sequence**

Replace the obsolete position-sorting tests with reducer tests that drive this event sequence:

```typescript
message_submitted('Check clusters')
reasoning_delta('I should inspect health.')
message_delta('I will inspect the clusters.')
tool_call_proposed(call-1, discover)
tool_call_completed(call-1, result with evidence_refs)
reasoning_delta('The result is healthy.')
message_delta('Both clusters are healthy.')
```

Assert the final timeline kinds are:

```typescript
['message', 'reasoning', 'message', 'tool-call', 'reasoning', 'message']
```

Assert the first item is the user message, the tool remains at its proposal index with `status: 'completed'`, reasoning and final text are separate segments, and tool evidence equals `['evidence:cluster-health']`.

- [ ] **Step 2: Write failing edge-case tests**

Add separate tests asserting:

- A tool proposed before Agent text produces `user -> tool -> empty Agent placeholder`.
- Two consecutive proposals produce `user -> tool1 -> tool2 -> one empty Agent placeholder`.
- Two consecutive reasoning deltas produce `user -> reasoning("AB") -> one empty Agent placeholder`.
- `run_finished`, `run_failed`, and `run_cancelled` remove a trailing empty Agent placeholder.
- JSON-string tool results containing `evidence_refs` attach evidence to the tool item.
- `A1 -> B1 -> A2 -> B2` insertion order remains unchanged.

- [ ] **Step 3: Run reducer tests and verify RED**

Run: `npm test -- --run src/entities/agent-event/model/workspace-reducer.test.ts`

Expected: FAIL because reasoning items and item-owned evidence do not exist, text crosses tool boundaries, and placeholders are not repositioned.

- [ ] **Step 4: Extend the timeline types**

Refactor `types.ts` to define:

```typescript
export type WorkspaceMessage = {
  kind: 'message'
  position: number | null
  id: string
  author: 'user' | 'agent'
  text: string
  evidence: string[]
}

export type WorkspaceReasoning = {
  kind: 'reasoning'
  position: number
  id: string
  text: string
  evidence: string[]
}
```

Add `evidence: string[]` to the `tool-call` variant and include `WorkspaceReasoning` in `WorkspaceTimelineItem`.

Update existing `MessageTimeline.test.tsx` message and tool fixtures with `evidence: []` so the repository remains type-correct before semantic rendering is introduced.

- [ ] **Step 5: Add evidence and placeholder helpers**

Implement focused helpers in `workspace-reducer.ts`:

```typescript
function withoutTrailingAgentPlaceholder(items: WorkspaceTimelineItem[]): WorkspaceTimelineItem[]
function withAgentPlaceholder(items: WorkspaceTimelineItem[], id: string): WorkspaceTimelineItem[]
function evidenceFromEvent(event: AgentEventPayload): string[]
function mergeUris(existing: string[], incoming: string[]): string[]
```

`evidenceFromEvent` must read direct `evidence` and `evidence_refs`, structured `result.evidence_refs`, and JSON-string results that parse to an object with `evidence_refs`. It returns deduplicated URI strings and never throws on malformed JSON.

- [ ] **Step 6: Implement semantic segmentation**

Apply these rules in `applyAgentEvent`:

- `reasoning_delta`: remove a trailing empty Agent placeholder, merge into a trailing reasoning item or append `reasoning-${position}`, attach direct event evidence to the reasoning owner, then append one empty placeholder `agent-after-reasoning-${position}`.
- `message_delta`: merge only into a trailing Agent message; otherwise append `agent-event-${position}`. Attach event evidence to that message.
- `tool_call_proposed`: remove a trailing empty Agent placeholder, append the tool with direct event evidence, then append `agent-after-tool-${position}`.
- `tool_call_completed`: update the matching tool in place, including result evidence, while preserving proposal fields omitted by completion; ignore unmatched completions.
- terminal events: remove a trailing empty Agent placeholder before returning terminal state.

Delete `sortTimeline` and its obsolete tests once it has no consumers.

- [ ] **Step 7: Run reducer tests and verify GREEN**

Run:

```bash
npm test -- --run src/entities/agent-event/model/workspace-reducer.test.ts
npm run typecheck
```

Expected: PASS.

- [ ] **Step 8: Commit the semantic reducer**

```bash
git add web/src/entities/agent-event/model/types.ts web/src/entities/agent-event/model/workspace-reducer.ts web/src/entities/agent-event/model/workspace-reducer.test.ts web/src/pages/workspace/ui/MessageTimeline.test.tsx
git commit -m "feat: segment workspace event timeline"
```

### Task 3: Render Reasoning, Tools, and Inline Evidence

**Files:**
- Create: `web/src/pages/workspace/ui/TimelineEvidence.tsx`
- Create: `web/src/pages/workspace/ui/ReasoningBlock.tsx`
- Create: `web/src/pages/workspace/ui/ToolCallCard.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- Delete: `web/src/pages/workspace/ui/EvidenceStrip.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/shared/i18n/locales/en-US.json`
- Modify: `web/src/shared/i18n/locales/zh-CN.json`
- Modify: `web/src/shared/i18n/i18n.test.ts`

**Interfaces:**
- Consumes: insertion-ordered `WorkspaceTimelineItem[]`
- Produces: ordered message rows, reasoning disclosures, and tool cards with inline evidence; approval items remain hidden

- [ ] **Step 1: Write failing semantic rendering tests**

Update `MessageTimeline.test.tsx` with a representative fixture:

```typescript
[
  user('Check clusters'),
  reasoning('Inspect health signals.'),
  agent('I will inspect the clusters.'),
  completedTool('discover', '2 clusters', ['evidence:cluster-health']),
  reasoning('Both results are healthy.'),
  agent('Both clusters are healthy.', ['evidence:answer']),
]
```

Assert DOM order by querying `[data-timeline-kind]` and expecting:

```typescript
['message', 'reasoning', 'message', 'tool-call', 'reasoning', 'message']
```

Also assert:

- The reasoning disclosure is labelled `Thinking` and contains its text.
- The tool card shows `discover`, `Completed`, the concise result summary, and `evidence:cluster-health`.
- Agent message evidence shows `evidence:answer` beneath that message.
- Approval content remains absent.
- The old global `Evidence` section is absent.
- English and Chinese contain the semantic timeline translation keys.

- [ ] **Step 2: Run MessageTimeline tests and verify RED**

Run: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx`

Expected: FAIL because only message items render.

- [ ] **Step 3: Add localized semantic timeline copy**

Add and test these values before rendering the components:

```json
// en-US
"workspace.thinking": "Thinking",
"workspace.toolRunning": "Running",
"workspace.toolCompleted": "Completed",
"workspace.toolArguments": "Arguments",
"workspace.toolResult": "Result",
"workspace.toolDetails": "Details"

// zh-CN
"workspace.thinking": "思考过程",
"workspace.toolRunning": "运行中",
"workspace.toolCompleted": "已完成",
"workspace.toolArguments": "参数",
"workspace.toolResult": "结果",
"workspace.toolDetails": "详情"
```

- [ ] **Step 4: Implement `TimelineEvidence`**

Render item-owned evidence using the existing safe `EvidenceLink`:

```tsx
export function TimelineEvidence({ evidence }: { evidence: string[] }) {
  if (evidence.length === 0) return null
  return (
    <ul className="tj-inline-evidence" aria-label={t('workspace.evidence')}>
      {evidence.map((uri) => (
        <li key={uri}><EvidenceLink uri={uri} /></li>
      ))}
    </ul>
  )
}
```

- [ ] **Step 5: Implement `ReasoningBlock`**

Use a native disclosure with React state initialized open:

```tsx
<details className="tj-reasoning" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
  <summary>
    <BulbOutlined aria-hidden="true" />
    <span>{t('workspace.thinking')}</span>
  </summary>
  <div className="tj-reasoning__content">
    <MarkdownMessage text={reasoning.text} />
  </div>
</details>
```

The component accepts `WorkspaceReasoning` and sets `data-timeline-kind="reasoning"`.

- [ ] **Step 6: Implement `ToolCallCard`**

The tool card header shows `ToolOutlined`, tool name, and localized running/completed text. Add pure helpers that safely parse JSON strings, select a string `summary` when present, and otherwise produce bounded formatted JSON/plain text for the expandable Arguments and Result sections. Render all values as React text, never with `dangerouslySetInnerHTML`.

The root uses `data-timeline-kind="tool-call"`; evidence renders outside the details body so it remains visible when details are collapsed.

- [ ] **Step 7: Render all supported timeline items**

In `MessageTimeline`, filter out only approvals and switch by `item.kind`:

- `message` -> existing `MessageRow`, plus `TimelineEvidence`
- `reasoning` -> `ReasoningBlock`
- `tool-call` -> `ToolCallCard`

Add `data-timeline-kind="message"` to message articles. Preserve the existing empty state when there are no visible items.

- [ ] **Step 8: Remove the global evidence strip**

Delete the `EvidenceStrip` import and JSX from `WorkspacePage.tsx`, then delete `EvidenceStrip.tsx`. Keep aggregate `state.evidence` in the reducer for compatibility.

- [ ] **Step 9: Run component, localization, and page tests and verify GREEN**

Run:

```bash
npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx src/pages/workspace/WorkspacePage.test.tsx src/shared/i18n/i18n.test.ts
```

Expected: PASS after updating WorkspacePage's stream fixture assertions to locate evidence inline with its owning message.

- [ ] **Step 10: Commit semantic rendering**

```bash
git add web/src/pages/workspace/ui/TimelineEvidence.tsx web/src/pages/workspace/ui/ReasoningBlock.tsx web/src/pages/workspace/ui/ToolCallCard.tsx web/src/pages/workspace/ui/MessageTimeline.tsx web/src/pages/workspace/ui/MessageTimeline.test.tsx web/src/pages/workspace/WorkspacePage.tsx web/src/pages/workspace/WorkspacePage.test.tsx web/src/pages/workspace/ui/EvidenceStrip.tsx web/src/shared/i18n/locales/en-US.json web/src/shared/i18n/locales/zh-CN.json web/src/shared/i18n/i18n.test.ts
git commit -m "feat: render semantic workspace events"
```

### Task 4: Apply Agentic Reasoning and Tool Styles

**Files:**
- Modify: `web/src/app/theme/workbench.css`
- Create: `web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx`

**Interfaces:**
- Consumes: `.tj-reasoning`, `.tj-tool-event`, and `.tj-inline-evidence` semantic markup
- Produces: compact, responsive Agentic styling and complete localized copy

- [ ] **Step 1: Add a failing semantic computed-style test**

Create `SemanticTimeline.layout.test.tsx` using the existing stylesheet injection pattern from `WorkspacePage.layout.test.tsx`. Render `MessageTimeline` with one reasoning item, one completed tool item, and inline evidence, then assert:

- `.tj-reasoning` has a solid left border and a non-empty background style.
- `.tj-reasoning` and `.tj-tool-event` use `box-sizing: border-box` and `width: 100%`.
- `.tj-tool-event__details pre` has bounded overflow.
- `.tj-inline-evidence` wraps long references without horizontal page overflow.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
npm test -- --run src/pages/workspace/ui/SemanticTimeline.layout.test.tsx
```

Expected: FAIL because the translations and semantic styles do not exist.

- [ ] **Step 3: Add compact Agentic styles**

Add focused CSS for:

- Reasoning: subtle neutral background, 3px neutral left rule, compact 12.5px text, disclosure summary with mono label, and an orange focus ring.
- Tool card: hairline border, panel background, compact header, status color, bounded details `pre` with `max-height` and `overflow: auto`.
- Inline evidence: neutral 1px bordered strip, small mono links, wrapping, no list bullets, compact vertical spacing.
- Mobile: reduce card padding and keep details/content within the conversation width.

Remove obsolete `.tj-evidence-strip` Workspace overrides after the component deletion. Preserve generic `.tj-evid` styles if another surface still uses them.

- [ ] **Step 4: Run focused tests and verify GREEN**

Run:

```bash
npm test -- --run src/pages/workspace/ui/SemanticTimeline.layout.test.tsx src/pages/workspace/WorkspacePage.layout.test.tsx src/pages/workspace/ui/MessageTimeline.test.tsx
```

Expected: PASS.

- [ ] **Step 5: Commit visual styling**

```bash
git add web/src/app/theme/workbench.css web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx
git commit -m "feat: style reasoning and tool events"
```

### Task 5: Full and Visual Verification

**Files:**
- Modify only files required to correct verification failures.

**Interfaces:**
- Consumes: completed backend and frontend semantic timeline
- Produces: verified event ordering, security boundary, responsive layout, and clean builds

- [ ] **Step 1: Run backend verification**

```bash
uv run pytest tests/unit/agent/test_runtime_chat.py tests/integration/api/test_sse.py
```

Expected: all selected backend tests pass.

- [ ] **Step 2: Run complete frontend verification**

From `web/`:

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Expected: all commands exit 0.

- [ ] **Step 3: Verify the representative timeline in a browser**

Use a local runtime that emits the approved fixture sequence or a temporary non-committed QA harness using the production components and styles:

```text
User -> Reasoning -> Agent text -> Tool running/completed with evidence -> Reasoning -> Agent text with evidence
```

At 1440x900 and 390x844, verify semantic DOM order, disclosure interaction, readable tool details, inline evidence wrapping, and conversation-only scrolling.

- [ ] **Step 4: Inspect browser logs and screenshots**

Confirm no new console errors, no raw HTML execution, no horizontal overflow, no global evidence strip, and no overlap with the fixed composer.

- [ ] **Step 5: Commit verification corrections when necessary**

If verification requires changes, rerun the affected focused tests and all commands from Steps 1-2, then stage only the explicit scoped paths reported by `git diff --name-only`. Commit with:

```bash
git commit -m "fix: refine semantic event timeline"
```
