# Agent Turn Tool Order and Default Token Design

## Goal

Ensure tool calls are visually owned by the Agent that invoked them, so the Agent name appears before reasoning, tool calls, and response text. Initialize the frontend authentication store with the operator-provided bearer token.

## Root Cause

The semantic timeline currently renders reasoning blocks, tool cards, and messages as independent siblings. Only an Agent message renders the `Tianji` author label. When a tool call is proposed, the reducer removes the empty trailing Agent placeholder and inserts the tool card before a fresh placeholder. If no Agent text preceded the tool call, the first visible author label therefore appears below the tool card.

## Design

### Agent turn rendering

`MessageTimeline` will partition visible timeline items into turns. A user message starts a user turn. All following reasoning, tool-call, and Agent-message items belong to one Agent turn until the next user message.

Each Agent turn will render one Agent container with the `Tianji` label at its top. Its semantic events remain in their original insertion order inside that container. User messages retain their existing presentation. Approval items remain excluded from this timeline because they are rendered elsewhere.

This is a presentation-only grouping. The reducer's event ordering, evidence ownership, tool completion updates, replay protection, and placeholder behavior remain unchanged.

### Default token

The shared Zustand authentication store will initialize `token` with the exact bearer token supplied by the operator instead of `null`. The value is intentionally hard-coded in the frontend source as requested. `setToken` and `clearToken` keep their existing behavior; clearing the token produces `null`, and no browser storage persistence is added.

The token will be present in the built JavaScript bundle and visible to users who can load the frontend. This exposure is accepted for this requested configuration.

## Testing

- Add a rendering regression test where a tool call is the first Agent event and assert the `Tianji` label precedes the tool card in DOM order.
- Preserve semantic event order inside a grouped Agent turn.
- Update authentication-store tests to assert the configured token is the initial in-memory value and is restored when the module is freshly loaded.
- Verify explicit token replacement and clearing still work.
- Run targeted Vitest tests, frontend type checking, linting, the frontend test suite, and a production build.

## Scope

No backend API, event schema, reducer contract, token persistence, or approval-flow behavior changes are included.
