# Workspace Semantic Event Timeline Design

## Goal

Render the Agent run as a semantic, ordered conversation timeline. Text chunks, tool calls, tool results, and their evidence must appear where they occurred instead of collapsing all Agent text into one message and placing evidence at the end.

## Event Model

The existing `WorkspaceTimelineItem` union remains the presentation model, but message entries become message segments rather than one accumulated message per run.

- `message`: one contiguous user or Agent text segment, with evidence references owned by that segment.
- `tool-call`: one semantic tool card anchored at proposal time and updated in place when the result arrives, with evidence references owned by the tool result.
- `approval`: remains available in the model but is outside this change's visible Workspace scope.

Server event positions continue to support replay and deduplication. Visible ordering is the reducer's insertion order. A completion event updates its existing tool card by `callId` and never moves it.

## Reducer Rules

Submitting a message appends the user message followed by one empty Agent placeholder.

When a `message_delta` arrives:

- If the trailing timeline item is an Agent message segment, append the text to it.
- If the trailing item is a tool call or another non-message item, append a new Agent message segment.
- Attach evidence references carried by the delta to that same message segment.

When `tool_call_proposed` arrives:

- Remove a trailing empty Agent placeholder, if present.
- Append the tool card at the event's current position.
- Append a fresh empty Agent placeholder after the tool card so the running state remains visible and subsequent text has the correct location.

This rule also handles consecutive or parallel proposals: each new proposal replaces only the trailing empty placeholder, preserving previously proposed tool cards in event order.

When `tool_call_completed` arrives:

- Find the matching tool card by `callId`.
- Update its status, tool name, result, and evidence in place.
- Do not append a second completion row and do not move the original card.

On `run_finished`, `run_failed`, or `run_cancelled`, remove a trailing empty Agent placeholder so a completed run cannot continue showing "Waiting for Agent".

## Evidence Ownership

The global evidence strip is removed from the Workspace conversation.

- `message_delta.evidence_refs` belong to the Agent message segment receiving that delta.
- Evidence references inside `tool_call_completed.result` belong to the matching tool card.
- Direct event-level `evidence` or `evidence_refs` values are attached to the semantic item created or updated by that event.
- References are deduplicated within their owning item.

The reducer may continue maintaining the aggregate `state.evidence` index for compatibility, but Workspace rendering no longer uses it as a bottom-of-conversation catch-all.

Evidence extraction must support structured result objects and JSON-string tool results when both contain an `evidence_refs` collection.

## Tool Card

The Workspace renders tool calls as compact cards between message segments.

The collapsed header shows:

- Tool name
- Running or completed status
- A concise result summary when available
- Inline evidence links when available

Arguments and the full result are available through an expandable details region. Unknown or malformed values render as bounded plain text and must not be interpreted as HTML.

The card uses the existing Agentic typography, borders, and color tokens. It must remain compact enough that tool-heavy runs do not crowd out the conversation.

## Rendering

`MessageTimeline` iterates all supported semantic timeline items in insertion order:

```text
User message
Agent text segment
Tool card (updated in place)
Agent text segment
Tool card
Agent text segment
```

Message chunks within one uninterrupted Agent segment continue to stream into the same Markdown message. A tool boundary starts a new Agent segment, preserving the event sequence without rendering every token as a separate row.

## Scope

Included:

- Frontend timeline type extensions for item-owned evidence.
- Reducer segmentation and placeholder lifecycle.
- Compact tool-call rendering.
- Inline evidence rendering.
- Removal of the bottom `EvidenceStrip` from Workspace.
- Unit and component regression coverage for ordered text/tool/text sequences, consecutive tools, completion updates, and evidence ownership.

Excluded:

- Backend event schema changes.
- Approval interaction redesign.
- Raw event-log presentation.
- Changes to SSE reconnect or deduplication behavior.

## Verification

Automated tests must cover at least:

1. `message_delta -> tool proposal -> tool completion -> message_delta` renders as Agent text, tool card, Agent text.
2. A tool proposal before any Agent text removes the initial empty placeholder and places the tool directly after the user message.
3. Consecutive tool proposals retain proposal order and only one trailing waiting placeholder.
4. Tool completion updates the original card without changing its position.
5. Message and tool evidence render inline with their owner and no global evidence strip remains.
6. Terminal events remove an unresolved empty Agent placeholder.
7. Multi-turn message order remains `A1 -> B1 -> A2 -> B2`.

The complete frontend typecheck, lint, test suite, and production build must remain green. Browser verification must inspect a representative ordered timeline at desktop and mobile sizes and confirm that tool cards remain readable within the conversation-only scroll region.
