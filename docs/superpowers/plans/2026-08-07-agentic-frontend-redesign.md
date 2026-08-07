# Agentic Frontend Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the Tianji shell and Workspace to match the selected Agentic prototype without changing routes, backend contracts, SSE behavior, or security boundaries.

**Architecture:** Keep the existing React 19, React Router, TanStack Query, reducer, and API layers. Replace the visual shell and Workspace presentation with focused React components backed by Agentic tokens, while leaving non-visible domain events in the reducer for protocol compatibility.

**Tech Stack:** React 19, TypeScript 5.9, Vite 8, Ant Design 6, React Router 7, TanStack Query 5, i18next, Vitest, Testing Library.

## Global Constraints

- Keep the six routes in this order: Workspace, Sessions, Operations, Approvals, Incidents, Administration.
- Use `#FF5701` accent, `#F6F6F1` canvas, `#FFFFFF` surface, and `#111827` primary text.
- Use Playfair Display/Noto Serif SC for display text, Noto Sans SC for body text, and JetBrains Mono for data text.
- Remove run phases, run-status panels, budget/elapsed panels, activity timeline, context rail, Workspace approval cards, and operation slips from Workspace rendering.
- Preserve reducers, SSE events, API clients, authentication, cancellation, Markdown safety, evidence-link safety, and internationalization.
- Do not add a route, backend endpoint, or persistence layer.
- Pass desktop 1440 x 900 and mobile 390 x 844 visual QA without horizontal overflow.

---

### Task 1: Agentic Tokens And Global Theme

**Files:**
- Create: `web/src/app/theme/theme.test.ts`
- Modify: `web/src/app/theme/tokens.ts`
- Modify: `web/src/app/theme/theme.ts`
- Modify: `web/src/app/theme/workbench.css`
- Modify: `DESIGN.md`

**Interfaces:**
- Consumes: Ant Design `ThemeConfig` and the existing `applyWorkbenchCssVars()` startup call.
- Produces: `semanticTokens` with Agentic color, type, radius, and layout values; CSS variables consumed by all later tasks.

- [ ] **Step 1: Write the failing token tests**

```ts
import { afterEach, describe, expect, it } from 'vitest'

import { semanticTokens } from './tokens'
import { applyWorkbenchCssVars, createWorkbenchTheme } from './theme'

describe('Agentic workbench theme', () => {
  afterEach(() => document.documentElement.removeAttribute('style'))

  it('uses the selected Agentic palette and typography', () => {
    expect(semanticTokens.color.primary).toBe('#FF5701')
    expect(semanticTokens.color.canvas).toBe('#F6F6F1')
    expect(semanticTokens.font.display).toContain('Playfair Display')
    expect(createWorkbenchTheme('light').token?.colorPrimary).toBe('#FF5701')
  })

  it('publishes Agentic CSS variables', () => {
    applyWorkbenchCssVars()
    expect(document.documentElement.style.getPropertyValue('--tianji-accent')).toBe('#FF5701')
    expect(document.documentElement.style.getPropertyValue('--tianji-canvas')).toBe('#F6F6F1')
    expect(document.documentElement.style.getPropertyValue('--tianji-display')).toContain('Playfair Display')
  })
})
```

- [ ] **Step 2: Run the theme test and verify RED**

Run: `npm test -- --run src/app/theme/theme.test.ts`

Expected: FAIL because the current semantic tokens are teal/graphite and do not expose `font` or `--tianji-accent`.

- [ ] **Step 3: Implement the Agentic token system**

Replace mission-log token values and names with the selected palette. Map the variables used by existing secondary pages to compatible Agentic values while adding explicit `--tianji-accent`, `--tianji-display`, `--tianji-sans`, and `--tianji-mono` variables. Configure Ant Design controls to use 6 px radii, 8 px surfaces, no primary shadow, white containers, and the warm canvas.

Replace `DESIGN.md` with a concise Agentic token and component contract matching the approved design spec. Remove obsolete blue/teal and mission-log guidance.

- [ ] **Step 4: Run the theme test and verify GREEN**

Run: `npm test -- --run src/app/theme/theme.test.ts`

Expected: 2 tests pass.

- [ ] **Step 5: Run typecheck and commit**

```bash
npm run typecheck
git add DESIGN.md web/src/app/theme
git commit -m "feat: apply Agentic design tokens"
```

---

### Task 2: Responsive Shell, Navigation, And Authentication Utility

**Files:**
- Create: `web/src/app/layout/PrimaryNavigation.test.tsx`
- Modify: `web/src/app/layout/AppShell.tsx`
- Modify: `web/src/app/layout/AppShell.test.tsx`
- Modify: `web/src/app/layout/AppHeader.tsx`
- Modify: `web/src/app/layout/AppHeader.test.tsx`
- Modify: `web/src/app/layout/PrimaryNavigation.tsx`
- Modify: `web/src/app/theme/workbench.css`

**Interfaces:**
- Consumes: React Router location/navigation, `useAuthStore`, `useLocale`, and Agentic CSS variables.
- Produces: responsive `.tj-app-shell`, `.tj-sidebar`, `.tj-topbar`, and six-link `.tj-nav` structure; header token popover updates the existing auth store.

- [ ] **Step 1: Write failing navigation and shell tests**

Test the six exact destinations and order, the `Tianji` brand, accessible active route, 236 px expanded desktop width, and the absence of Ant Design's `Layout.Sider` breakpoint collapse contract. Assert the collapse button still switches the shell to the 80 px desktop rail.

```ts
const links = screen.getAllByRole('link')
expect(links.map((link) => link.textContent)).toEqual([
  'Agent Workspace', 'Sessions', 'Operations', 'Approvals', 'Incidents', 'Administration',
])
expect(screen.getByRole('navigation', { name: /primary/i })).toHaveClass('tj-nav')
expect(screen.getByRole('link', { name: 'Agent Workspace' })).toHaveAttribute('aria-current', 'page')
```

- [ ] **Step 2: Write failing header authentication test**

Wrap `AppHeader` in `MemoryRouter`, open the `Authentication settings` popover, verify the field has `type="password"` and `autocomplete="off"`, enter `secret-token`, and assert `useAuthStore.getState().token === 'secret-token'`. Keep the existing locale persistence test.

- [ ] **Step 3: Run layout tests and verify RED**

Run: `npm test -- --run src/app/layout/AppShell.test.tsx src/app/layout/AppHeader.test.tsx src/app/layout/PrimaryNavigation.test.tsx`

Expected: FAIL because the current shell uses `Layout.Sider`, the navigation is an Ant Menu, and token entry is still in Workspace.

- [ ] **Step 4: Implement the shell and navigation**

Use semantic HTML (`div`, `aside`, `header`, `main`) with CSS grid on desktop and stacked layout below 760 px. Build navigation from the existing route list with `NavLink` and icons from `@ant-design/icons`; use the letter `T` brand tile instead of handcrafted SVG artwork. CSS renders a vertical 236 px rail on desktop and a 3 x 2 grid on mobile. Collapsed desktop mode remains 80 px and is not applied on mobile.

- [ ] **Step 5: Implement the header utility**

Use the current route to display its translated title. Keep the locale segmented control. Add an icon button with an Ant Design `Popover` and `Input.Password` bound directly to `useAuthStore`; show authenticated state without exposing token content.

- [ ] **Step 6: Run layout tests and verify GREEN**

Run: `npm test -- --run src/app/layout/AppShell.test.tsx src/app/layout/AppHeader.test.tsx src/app/layout/PrimaryNavigation.test.tsx`

Expected: all shell, navigation, locale, and authentication tests pass.

- [ ] **Step 7: Run typecheck and commit**

```bash
npm run typecheck
git add web/src/app/layout web/src/app/theme/workbench.css
git commit -m "feat: rebuild the responsive Agentic shell"
```

---

### Task 3: Conversation-First Workspace Components

**Files:**
- Create: `web/src/pages/workspace/ui/EvidenceStrip.tsx`
- Create: `web/src/pages/workspace/ui/WorkspaceContext.tsx`
- Create: `web/src/pages/workspace/ui/MessageComposer.test.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- Modify: `web/src/pages/workspace/ui/MessageComposer.tsx`
- Modify: `web/src/app/theme/workbench.css`
- Modify: `web/src/shared/i18n/locales/en-US.json`
- Modify: `web/src/shared/i18n/locales/zh-CN.json`

**Interfaces:**
- Consumes: `WorkspaceTimelineItem[]`, `ConversationScope`, safe `EvidenceLink`, draft/send/cancel callbacks, and translations.
- Produces: message-only timeline, suggestion actions, read-only context strip, inline evidence, and Agentic composer.

- [ ] **Step 1: Write failing message-only timeline tests**

Update `MessageTimeline.test.tsx` so a mixed timeline renders user and agent messages in chronological order but does not render tool names, approval summaries, approve, or reject controls. Keep Markdown and waiting-message assertions. Add a suggestion test that clicks `checkout-api restart` and receives the exact string through `onSuggestion`.

- [ ] **Step 2: Write failing composer keyboard tests**

Test that Enter sends a non-empty draft, Shift+Enter does not send, disabled state prevents send, and the cancel icon button only appears when `canCancel` is true.

```ts
await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Check payments{enter}')
expect(onSend).toHaveBeenCalledOnce()

await user.type(screen.getByRole('textbox', { name: 'Message' }), '{shift>}{enter}{/shift}')
expect(onSend).not.toHaveBeenCalled()
```

- [ ] **Step 3: Run focused component tests and verify RED**

Run: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx src/pages/workspace/ui/MessageComposer.test.tsx`

Expected: FAIL because the current timeline renders tool and approval cards, uses the mission-log composition, and has no focused composer test file.

- [ ] **Step 4: Implement the simplified components**

Filter the sorted timeline to `kind === 'message'` before rendering. Use text metadata, editorial message spacing, `MarkdownMessage`, and no custom SVGs. Build `WorkspaceContext` as two read-only metadata fields derived from `environment`, `cluster_ids`, and `namespaces`. Build `EvidenceStrip` from safe `EvidenceLink` values. Restyle the composer with the orange send icon from `@ant-design/icons`, visible focus ring, stable 44 px controls, and a secondary stop icon only for active cancellation.

- [ ] **Step 5: Update localized copy**

Add exact English and Chinese keys for the eyebrow, prompt-led title, context labels, empty-state heading/body, suggestion labels, authentication settings, and signed-in state. Keep old keys still used outside deleted Workspace presentation files.

- [ ] **Step 6: Run focused component tests and verify GREEN**

Run: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx src/pages/workspace/ui/MessageComposer.test.tsx`

Expected: all focused component tests pass.

- [ ] **Step 7: Run typecheck and commit**

```bash
npm run typecheck
git add web/src/pages/workspace/ui web/src/shared/i18n web/src/app/theme/workbench.css
git commit -m "feat: simplify Agentic conversation components"
```

---

### Task 4: Workspace Integration And Obsolete Presentation Removal

**Files:**
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.test.tsx`
- Delete: `web/src/pages/workspace/ui/RunDeck.tsx`
- Delete: `web/src/pages/workspace/ui/RunContextRail.tsx`
- Delete: `web/src/pages/workspace/ui/OperationSlip.tsx`
- Delete: `web/src/pages/workspace/ui/run-state.ts`

**Interfaces:**
- Consumes: existing conversation creation, message send, cancellation, reducer, SSE client, auth store, simplified components, and `ConnectionBanner`.
- Produces: production Workspace matching the selected single-column prototype while retaining request, stream, reset, and cleanup behavior.

- [ ] **Step 1: Rewrite Workspace expectations before production code**

Update the empty test to expect the prompt-led heading, read-only Environment and Scope strip, suggestions, and disabled composer. Assert that `Run status`, `Budget and elapsed`, `Phase timeline`, `Approvals`, `Run details`, and `No active Run` are absent.

Update the stream test to assert the user question, agent result, empty composer, and New Session reset without asserting a completed-status pill. Keep request failure, cancellation, retry, and unmount tests, targeting the composer cancel button by accessible name.

- [ ] **Step 2: Run Workspace tests and verify RED**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`

Expected: FAIL because the current page renders the Run deck, context rail, and workspace token input.

- [ ] **Step 3: Implement the single-column Workspace**

Remove `Grid`, approval mutation, `RunDeck`, and `RunContextRail` composition. Keep conversation creation, message send, cancellation, SSE subscription, reducer dispatch, scope updates, draft preservation, and reset. Compose the heading/New Session row, `WorkspaceContext`, attention-only `ConnectionBanner`, `MessageTimeline`, `EvidenceStrip`, and sticky `MessageComposer` inside `.tj-workspace`.

Remove token input from the page because Task 2 provides the authenticated header control. Pass only message items to visible conversation rendering while the reducer retains all event data.

- [ ] **Step 4: Delete obsolete Workspace presentation modules**

Delete the four no-longer-imported telemetry/operation files. Keep `ApprovalGate` and all reducer/API types because they remain valid domain capabilities outside this Workspace presentation.

- [ ] **Step 5: Run Workspace tests and verify GREEN**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`

Expected: all Workspace lifecycle, cancellation, reset, and simplified-presentation tests pass.

- [ ] **Step 6: Run related regression tests and commit**

```bash
npm test -- --run src/entities/agent-event/model/workspace-reducer.test.ts src/pages/workspace/workspace-security.test.tsx src/shared/ui/MarkdownMessage.test.tsx src/entities/evidence/ui/EvidenceLink.test.tsx
npm run typecheck
git add web/src/pages/workspace
git commit -m "feat: make Workspace conversation first"
```

---

### Task 5: Automated Verification And Design QA

**Files:**
- Create: `design-qa.md`
- Create: `docs/design/agentic-workspace-reference.png`
- Create: `docs/design/agentic-workspace-implementation-desktop.png`
- Create: `docs/design/agentic-workspace-implementation-mobile.png`
- Modify: files with P0/P1/P2 findings from the QA loop only.

**Interfaces:**
- Consumes: selected Open Design artifact, built Vite application, Browser viewport and screenshot capabilities.
- Produces: passing automated gates, source and implementation captures, a passing QA report, and a running local preview.

- [ ] **Step 1: Run the complete automated gates**

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Expected: 0 type errors, 0 lint warnings/errors, all tests pass, and Vite build exits 0.

- [ ] **Step 2: Start the Vite server**

Run: `npm run dev -- --host 127.0.0.1 --port 4173 --strictPort`

Keep the process running through visual QA and handoff.

- [ ] **Step 3: Capture matching source and implementation states**

Capture the Open Design empty Workspace and the implementation empty Workspace at 1440 x 900. Capture the implementation at 390 x 844. Verify all six mobile navigation items are visible and the document width equals the viewport width.

- [ ] **Step 4: Test primary interactions in the browser**

Verify locale switching, authentication popover, suggestion-to-composer, Enter send, Shift+Enter newline, cancellation affordance, New Session reset, route navigation, focus states, and absence of console errors.

- [ ] **Step 5: Write and iterate `design-qa.md`**

Compare source and implementation screenshots together. Record fonts/typography, spacing/layout rhythm, colors/tokens, image/asset fidelity, copy/content, responsive behavior, and interaction states. Fix every P0/P1/P2 finding, recapture, and repeat until the report ends with:

```text
final result: passed
```

- [ ] **Step 6: Run final verification and commit**

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
git add design-qa.md docs/design web DESIGN.md
git commit -m "test: verify Agentic frontend redesign"
```
