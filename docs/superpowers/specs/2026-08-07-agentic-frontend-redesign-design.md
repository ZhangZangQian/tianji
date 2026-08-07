# Agentic Frontend Redesign

**Status:** Approved for implementation

**Date:** 2026-08-07

## Objective

Rebuild Tianji's frontend presentation around the selected Open Design Agentic prototype while preserving the existing React Router routes, query and mutation boundaries, SSE stream behavior, security controls, internationalization, and backend contracts.

The application should feel like a focused operations agent rather than a telemetry dashboard. The workspace becomes a quiet, single-column conversation surface. Global navigation remains the same six destinations.

## Visual Source Of Truth

- Open Design project: `Tianji Agentic Prototype`
- Artifact: `intelligent-ops-agent-agentic.html`
- Local source: `/Users/zhangyong/Library/Application Support/Open Design/namespaces/release-stable/data/projects/tianji-agentic-prototype/intelligent-ops-agent-agentic.html`
- Required desktop reference: 1440 x 900
- Required mobile reference: 390 x 844

The prototype defines composition, hierarchy, palette, typography, spacing, control shapes, empty state, composer, and responsive navigation. Production behavior remains grounded in the existing application rather than the prototype's mock responses.

## Product Scope

### Global shell

Keep these six routes and their order unchanged:

1. Workspace
2. Sessions
3. Operations
4. Approvals
5. Incidents
6. Administration

On desktop, render them in a fixed 236 px white navigation rail. On mobile, move the same six items into a two-row, three-column navigation area so no item is hidden or horizontally scrolled. The active item uses a restrained orange-tinted surface and border.

The top bar contains the current page title and compact operator utilities. Locale switching remains available. Bearer-token entry moves out of the workspace body into the operator utility so authentication remains functional without competing with the conversation.

### Agentic design system

Replace the current blue/teal mission-log system with these semantic foundations:

- Accent: `#FF5701`
- Canvas: `#F6F6F1`
- Surface: `#FFFFFF`
- Primary text: `#111827`
- Secondary text: `#374151`
- Muted text: `#6B7280`
- Border: `#D7D8D1`
- Soft border: `#E9E9E3`
- Display font: Playfair Display with Noto Serif SC fallback
- Body font: Noto Sans SC with system sans-serif fallback
- Data font: JetBrains Mono with system monospace fallback
- Control radius: 6 px
- Surface radius: 8 px maximum
- Layout hierarchy is carried by whitespace, borders, and type rather than decorative cards or shadows.

Ant Design remains the component runtime for accessibility and behavior. Its seed and component tokens are remapped to the Agentic system, and focused CSS supplies the composition that Ant Design tokens cannot express.

### Workspace

The workspace is a centered single column with a maximum content width of 900 px and contains:

- Agentic eyebrow and the prompt-led page title.
- A compact New Session action.
- A truthful read-only context strip derived from the current conversation scope. It must not look editable when no supported scope-selection workflow exists.
- Empty-state copy and three suggestion buttons.
- User and agent messages rendered as quiet editorial rows.
- Evidence rendered inline after the conversation when evidence exists.
- An error or connection banner only when user action or attention is required.
- A sticky composer with Enter-to-send, Shift+Enter-to-newline, send, and an unobtrusive cancel control only while cancellation is possible.

The following are removed from Workspace rendering for this milestone:

- Run phase nodes and trace tape.
- Run status cards or pills.
- Budget and elapsed-time panels.
- Activity or phase timeline.
- Context inspector/right rail and its mobile drawer.
- Workspace approval cards and approval counts.
- Operation summary panels and raw tool-call slips.

Reducers and event types for these data remain intact. The redesign changes presentation, not the server protocol. Dedicated routes also remain available even when their current content is a milestone placeholder.

### Other routes

Sessions, Operations, Approvals, Incidents, and Administration retain their existing functionality and route structure. They inherit the Agentic shell, typography, colors, and control tokens. Deep page-specific redesign outside Workspace is not part of this pass.

## Component Boundaries

- `AppShell` owns responsive shell composition only.
- `PrimaryNavigation` owns route metadata and navigation rendering.
- `AppHeader` owns title, locale, and authentication utility.
- `WorkspacePage` owns conversation lifecycle and composes the simplified workspace.
- `WorkspaceContext` presents scope as read-only metadata.
- `MessageTimeline` presents only user and agent conversation content.
- `EvidenceStrip` presents safe evidence links outside telemetry panels.
- `MessageComposer` owns keyboard semantics and run cancellation affordance.
- Domain reducers, API clients, and stream clients keep their current responsibilities.

## Error And State Behavior

- Missing token keeps send disabled and the header authentication utility visibly unauthenticated.
- Request failures preserve the draft and show a concise error banner above the conversation.
- Offline, authentication, and terminal stream states keep their existing accessible messaging.
- Empty, waiting, streaming, completed, failed, and cancelled domain states remain in the reducer even when no status dashboard is rendered.
- New Session clears the active conversation, run, draft, scope, and rendered conversation.
- Untrusted message and tool content remains rendered through existing safe React and Markdown boundaries.

## Responsive And Accessibility Requirements

- No horizontal document overflow at 1440 x 900 or 390 x 844.
- All six navigation items remain visible at 390 px width.
- Persistent controls cannot overlap content or each other.
- Focus indicators use the Agentic accent and remain visible on canvas and surface colors.
- Buttons and links retain semantic elements and accessible names.
- The conversation remains an `aria-live` region.
- Text must wrap without clipping; no viewport-scaled font sizing.

## Testing And Verification

Use test-first changes for behavior and component contracts:

- Shell tests cover six navigation destinations, desktop width, mobile navigation mode, and manual collapse where retained.
- Header tests cover locale and bearer-token entry without exposing the token as plain text.
- Workspace tests cover simplified empty state, removed telemetry surfaces, suggestions, send, cancellation, reset, request failure, and stream cleanup.
- Message timeline tests cover message-only rendering, waiting copy, Markdown safety, and omission of tool/approval cards.
- Existing reducer, API, security, evidence, and Markdown tests remain green.

Required automated gates:

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Required visual gates:

- Compare the source prototype and implementation at 1440 x 900.
- Compare mobile layouts at 390 x 844.
- Check primary interaction states and browser console errors.
- Save `design-qa.md` with `final result: passed` before handoff.

## Non-Goals

- No backend or API schema changes.
- No new persistence, authentication provider, or route.
- No implementation of the placeholder secondary pages.
- No removal of domain event or approval support from reducers and transport code.
- No dark theme in this pass.
