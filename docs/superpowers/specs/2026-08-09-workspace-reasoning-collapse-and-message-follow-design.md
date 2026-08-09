# Workspace Reasoning Collapse and Message Follow Design

## Goal

Make long-running workspace conversations easier to follow by automatically collapsing a reasoning block once that reasoning is complete and by keeping new conversation content visible only while the operator is already following the bottom of the timeline.

## Scope

This change is limited to the React workbench workspace timeline. It does not change backend events, SSE payloads, the workspace reducer's domain types, message persistence, tool-call presentation, approvals, or the composer layout.

## Confirmed Interaction Rules

### Reasoning blocks

- The currently active reasoning block starts expanded.
- A reasoning block becomes complete as soon as a later substantive item appears in the same Agent turn. Substantive items are a non-empty Agent message or a tool call; the reducer's empty trailing Agent placeholder does not count.
- A still-active reasoning block also becomes complete when the run leaves an active streaming state, including waiting for approval, completion, failure, or cancellation.
- The active-to-complete transition automatically closes the block once.
- If the operator manually closes an active block, later reasoning deltas do not force it open again.
- If the operator manually reopens a completed block, later message deltas do not force it closed again.
- Previously completed reasoning rendered on initial mount starts collapsed.

### Conversation scrolling

- The conversation is considered pinned to the bottom while it is within 48 CSS pixels of the bottom edge.
- When pinned, new timeline content keeps the scroll container at the bottom.
- When the operator scrolls upward beyond the threshold, incoming reasoning, message, and tool updates do not change the scroll position.
- A newly submitted user message always moves the conversation to the bottom, even if the operator was reviewing earlier history.
- Scrolling is immediate rather than smooth so frequent streaming updates do not queue animations or create visible jitter.
- Empty-state changes and unrelated workspace state updates do not trigger scrolling.

## Recommended Architecture

### Derive active reasoning in the presentation layer

`MessageTimeline` will receive the current `WorkspaceStatus` in addition to the existing timeline items. While grouping items into turns, it will determine whether each reasoning item is active:

1. Only `streaming` and `reconnecting` are active run states for this purpose.
2. A reasoning item is active only when no later substantive item exists in its Agent turn.
3. Empty Agent placeholders are ignored when checking for later content.

This keeps completion inference close to the UI behavior that needs it. The reducer remains responsible only for preserving event order and content, and no synthetic reasoning-completed domain event is introduced.

### Make automatic collapse transition-based

`ReasoningBlock` will accept an `active: boolean` prop. Its local `open` state remains the source of truth for user interaction. A small effect observes only transitions of `active`:

- initial active block: open;
- initial completed block: closed;
- `active: true -> false`: close once;
- unchanged `active`: preserve the operator's current open or closed choice.

This avoids resetting the block on every streaming render.

### Isolate scroll-follow behavior in a hook

A focused `useConversationAutoScroll` hook will own:

- the conversation container ref;
- the pinned-to-bottom ref updated by scroll events;
- the previous submitted-user-message count;
- a layout effect that moves to `scrollHeight` when the timeline changes and either the container was pinned or a new user message was submitted.

`WorkspacePage` owns the scroll container, so it will attach the hook's ref and scroll handler to `.tj-workspace__conversation`. The hook consumes a stable timeline change key and the count of submitted user messages; it does not inspect rendered DOM children or use a mutation observer.

## Data Flow

1. SSE events update `WorkspaceState.timeline` and `WorkspaceState.status` through the existing reducer.
2. `WorkspacePage` passes `state.timeline` and `state.status` to `MessageTimeline`.
3. `MessageTimeline` marks reasoning items active or complete while grouping the timeline into turns.
4. `ReasoningBlock` performs a one-time close when its active state becomes complete.
5. The auto-scroll hook observes timeline changes after layout. It keeps the container at the bottom only when pinned, except that a new user message always forces the bottom position.

## Accessibility and Motion

- Reasoning continues to use native `details` and `summary` semantics and remains keyboard-operable.
- No focus is moved when a block closes or when the conversation scrolls.
- Immediate scrolling avoids animation and therefore does not require a separate reduced-motion branch.
- The existing polite live region remains unchanged.

## Testing Strategy

### Reasoning unit tests

- Active reasoning initially renders open.
- Completed reasoning initially renders closed.
- Transitioning from active to complete closes it.
- Manual close during active reasoning survives text updates.
- Manual reopen after completion survives later message updates.
- A later empty Agent placeholder does not complete reasoning, while a later non-empty message or tool call does.
- Terminal and approval-waiting statuses complete otherwise trailing reasoning.

### Scroll hook tests

- A pinned container scrolls to its new `scrollHeight` when the timeline changes.
- A container more than 48 pixels from the bottom preserves its position on incoming Agent content.
- A new user-message count forces the bottom position from a scrolled-up state.
- Moving back within the threshold resumes automatic following.
- Unchanged timeline input does not scroll.

### Integration and browser QA

- Workspace streaming tests cover reasoning followed by message output and confirm automatic collapse.
- Browser QA uses a long conversation to verify bottom following, upward-history review, resuming near the bottom, manual reasoning toggles, and mobile behavior.
- Run the complete frontend test suite, type checking, linting, and production build.

## Alternatives Considered

### Store reasoning completion in the reducer

Adding an `active` or `completed` field to `WorkspaceReasoning` would make the UI prop explicit, but the backend does not emit a reasoning-completed event. The reducer would still infer completion from later events, widening domain and test changes without adding authoritative information.

### Observe DOM mutations and call `scrollIntoView`

A mutation observer could react to rendered content directly, but it would couple behavior to DOM structure, fire for unrelated mutations, and make user-scroll intent harder to preserve. Timeline-derived inputs and an owned scroll container are more deterministic and testable.

## Non-Goals

- Adding unread-message badges or a floating "jump to latest" button.
- Persisting reasoning expansion state across page reloads or sessions.
- Smooth animated scrolling.
- Changing reasoning copy, icons, colors, or tool-card collapse behavior.
- Modifying backend event schemas or adding a reasoning-completed SSE event.
