# Workspace Semantic Event Timeline Design

## Goal

Render the Agent run as a semantic, ordered conversation timeline. Reasoning summaries, text chunks, tool calls, tool results, and their evidence must appear where they occurred instead of collapsing all Agent output into one message and placing evidence at the end.

## Event Model

The existing `WorkspaceTimelineItem` union remains the presentation model, but message entries become message segments rather than one accumulated message per run.

- `message`: one contiguous user or Agent text segment, with evidence references owned by that segment.
- `reasoning`: one contiguous provider-exposed reasoning segment, visually distinct from the final answer.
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

## Reasoning Content

Reasoning is not currently available in the frontend event schema. The backend adds a `reasoning_delta` Agent event containing presentation-safe reasoning text.

The runtime reads LangChain's standardized `message.content_blocks` representation. Blocks with `type: "reasoning"` and a string `reasoning` value produce `reasoning_delta`; blocks with `type: "text"` continue to produce `message_delta`. Events are emitted in content-block order so reasoning and answer text cannot be reordered.

Only reasoning content explicitly returned by the configured model provider is eligible. Tianji does not infer, reconstruct, or fabricate hidden chain-of-thought. Provider signatures, encrypted values, IDs, and `extras` metadata are never persisted or sent to the browser.

On the frontend:

- A reasoning delta removes a trailing empty Agent placeholder before inserting or updating the reasoning segment.
- Consecutive `reasoning_delta` events append to the same reasoning segment.
- A fresh empty Agent placeholder is kept after the reasoning segment so subsequent answer text and the streaming waiting state appear in the correct location.
- A message, tool call, approval, or terminal event closes the current reasoning segment.
- A later reasoning delta creates a new segment at its new event position.
- Empty reasoning blocks are ignored.

The reasoning component uses a special, compact visual treatment:

- A subtle neutral tinted background and left rule distinct from final answers and tool cards, reserving orange for keyboard focus.
- A localized "Thinking" / "思考过程" label with a small reasoning icon.
- Muted text color and slightly smaller typography than the final answer.
- A user-controlled disclosure so long reasoning can be collapsed without removing its place in the timeline.
- Streaming reasoning opens visibly by default and shows the existing animated cursor treatment.

Reasoning is rendered as bounded plain text or safe Markdown using the same sanitization boundary as Agent messages. It must never render arbitrary HTML.

## Evidence Ownership

The global evidence strip is removed from the Workspace conversation.

- `message_delta.evidence_refs` belong to the Agent message segment receiving that delta.
- Direct evidence on reasoning deltas belongs to the reasoning segment receiving that delta.
- Direct evidence on tool proposals belongs to the proposed tool card.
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
Reasoning segment
Agent text segment
Tool card (updated in place)
Reasoning segment
Agent text segment
Tool card
Agent text segment
```

Reasoning and message chunks each merge only with an immediately preceding segment of the same kind. A reasoning, tool, approval, or message boundary starts a new segment, preserving the event sequence without rendering every token as a separate row.

## Scope

Included:

- Backend `reasoning_delta` event and standardized LangChain content-block translation.
- Frontend timeline type extensions for item-owned evidence.
- Reducer segmentation and placeholder lifecycle.
- Distinct, collapsible reasoning rendering.
- Compact tool-call rendering.
- Inline evidence rendering.
- Removal of the bottom `EvidenceStrip` from Workspace.
- Unit and component regression coverage for ordered text/tool/text sequences, consecutive tools, completion updates, and evidence ownership.

Excluded:

- Provider-specific reasoning metadata and encrypted/signature fields.
- Inferred or reconstructed hidden chain-of-thought.
- Approval interaction redesign.
- Raw event-log presentation.
- Changes to SSE reconnect or deduplication behavior.

## Verification

Automated tests must cover at least:

1. LangChain reasoning and text content blocks emit `reasoning_delta` and `message_delta` in block order.
2. Provider metadata, signatures, and extras are not persisted in reasoning events.
3. `reasoning_delta -> message_delta -> tool proposal -> tool completion -> reasoning_delta -> message_delta` renders in that exact semantic order.
4. Consecutive reasoning chunks merge into one specially styled reasoning segment.
5. `message_delta -> tool proposal -> tool completion -> message_delta` renders as Agent text, tool card, Agent text.
6. A tool proposal before any Agent text removes the initial empty placeholder and places the tool directly after the user message.
7. Consecutive tool proposals retain proposal order and only one trailing waiting placeholder.
8. Tool completion updates the original card without changing its position.
9. Message and tool evidence render inline with their owner and no global evidence strip remains.
10. Terminal events remove an unresolved empty Agent placeholder.
11. Multi-turn message order remains `A1 -> B1 -> A2 -> B2`.

The relevant backend runtime and event tests must remain green. The complete frontend typecheck, lint, test suite, and production build must remain green. Browser verification must inspect a representative ordered timeline at desktop and mobile sizes and confirm that reasoning panels and tool cards remain readable within the conversation-only scroll region.
