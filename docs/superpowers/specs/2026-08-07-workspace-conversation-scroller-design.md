# Workspace Conversation Scroller Design

## Goal

Keep the Workspace controls and context visible while long conversation history scrolls independently. Maximize the usable message viewport without changing the global navigation structure or the established Agentic visual system.

## Layout

The Workspace fills the viewport height remaining below the global top bar. Its inner frame uses a constrained five-row grid:

1. A compact heading row containing the Workspace title and New session action.
2. A compact Environment and Scope row.
3. An optional actionable connection banner row.
4. A `minmax(0, 1fr)` conversation row.
5. A fixed composer row.

Only the conversation row scrolls vertically. The heading, context, banners, and composer stay outside the scroll container. The page itself must not gain a vertical scrollbar when these fixed rows and an empty conversation fit in the viewport.

The heading becomes a single compact row. The redundant eyebrow is removed, the title uses panel-scale typography, and vertical padding and gaps are reduced. Environment and Scope remain readable in one compact row. The composer remains fully visible at the bottom of the Workspace.

Desktop and mobile use the same scroll ownership model. Mobile dimensions become denser, but controls must remain usable and text must wrap rather than overlap.

## Connection Feedback

Connection feedback is limited to states that require awareness or action:

- Request errors
- Authorization errors
- Offline state
- Reconnecting state
- Conversation creation in progress

A terminal stream state renders no banner. Normal completion, cancellation, or stream termination must not show "Run stream ended", "已终止", or another conversation-status equivalent.

## Component Boundaries

`WorkspacePage` keeps the existing semantic order and component boundaries. Layout behavior is owned by Workspace CSS rather than additional React state or scroll listeners.

`ConnectionBanner` continues to map actionable runtime states to accessible alerts. The terminal branch is removed; the underlying connection state remains available to the reducer and stream client without being presented as conversation status.

No global navigation, routing, API, reducer, or stream behavior changes are included.

## Responsive Behavior

On desktop, the Workspace height is the viewport minus the 64px global top bar. On mobile, it is the viewport minus the existing mobile navigation and 52px top bar. The implementation should use stable shell dimensions and `min-height: 0` propagation so the conversation row can shrink and own overflow.

The message scrollbar appears only when history exceeds the available conversation height. Empty and short conversations must not create a document-level scrollbar.

## Verification

Automated coverage must verify that a terminal connection state renders no banner while error, offline, and reconnecting alerts remain visible. Layout selectors must establish the conversation region as the sole Workspace scroll container.

Visual verification must cover desktop and mobile viewports with both short and long conversation content. It must confirm:

- Workspace title, New session, Environment, Scope, and composer remain visible.
- Only conversation history moves when scrolling.
- The conversation viewport receives the majority of remaining vertical space.
- No incoherent overlap or unnecessary page-level scrollbar appears.
- No terminal completion banner is displayed.
