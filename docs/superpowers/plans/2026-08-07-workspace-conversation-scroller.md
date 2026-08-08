# Workspace Conversation Scroller Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Workspace controls and context visible while only long conversation history scrolls, and remove terminal conversation-status feedback.

**Architecture:** Constrain the application shell to the viewport, let shell grids allocate the height remaining below global navigation, and use a five-row Workspace grid whose conversation row is `minmax(0, 1fr)`. Keep runtime state unchanged, but limit `ConnectionBanner` to actionable states so terminal connections render nothing.

**Tech Stack:** React 19, TypeScript 5.9, Ant Design 6, CSS Grid, Vitest 4, Testing Library, jsdom

## Global Constraints

- Preserve the global navigation structure and established Agentic visual system.
- Only the conversation row scrolls vertically.
- Workspace title, New session, Environment, Scope, actionable banners, and composer remain outside the scroll container.
- Terminal, completed, and cancelled states do not render a conversation-status banner.
- Do not change routing, APIs, reducer behavior, or stream behavior.
- Desktop Workspace height is the viewport minus the 64px top bar.
- Mobile Workspace height accounts for the existing mobile navigation and 52px top bar.

---

### Task 1: Remove Terminal Status Presentation

**Files:**
- Modify: `web/src/pages/workspace/WorkspacePage.test.tsx`
- Modify: `web/src/pages/workspace/ui/ConnectionBanner.tsx`

**Interfaces:**
- Consumes: `ConnectionBanner({ status, error, connection })`
- Produces: `null` for `connection === 'terminal'`; existing accessible alerts for error, auth error, offline, reconnecting, and conversation creation states

- [ ] **Step 1: Write the failing terminal-state behavior test**

Change the connection-banner test so the terminal render asserts that no alert or terminal copy is present, then continue to verify the existing auth and offline alerts after rerender:

```tsx
it('hides terminal state while keeping attention-required connection states accessible', () => {
  const rendered = render(<ConnectionBanner status="completed" error={null} connection="terminal" />)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.queryByText('Run stream ended.')).not.toBeInTheDocument()

  rendered.rerender(<ConnectionBanner status="failed" error={null} connection="auth-error" />)
  expect(screen.getByText('Stream access was denied.')).toBeInTheDocument()

  rendered.rerender(<ConnectionBanner status="reconnecting" error={null} connection="offline" />)
  expect(screen.getByText('You are offline. Reconnecting when available.')).toBeInTheDocument()
})
```

- [ ] **Step 2: Run the focused test and verify RED**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`

Expected: FAIL because the terminal branch still renders an Ant Design success alert containing `Run stream ended.`

- [ ] **Step 3: Remove the terminal presentation branch**

Delete the terminal condition from `ConnectionBanner`:

```tsx
// Remove this branch:
if (connection === 'terminal') return <Alert type="success" showIcon title={t('workspace.terminal')} />
```

Leave all actionable branches and their precedence unchanged.

- [ ] **Step 4: Run the focused test and verify GREEN**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`

Expected: PASS.

- [ ] **Step 5: Commit the terminal-state change**

```bash
git add web/src/pages/workspace/WorkspacePage.test.tsx web/src/pages/workspace/ui/ConnectionBanner.tsx
git commit -m "fix: hide terminal workspace status"
```

### Task 2: Constrain Workspace and Isolate Conversation Scrolling

**Files:**
- Create: `web/src/pages/workspace/WorkspacePage.layout.test.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/app/theme/workbench.css`

**Interfaces:**
- Consumes: existing `.tj-main-shell`, `.tj-main-content`, `.tj-workspace`, `.tj-workspace__inner`, `.tj-workspace__conversation`, and `.tj-workspace__composer` DOM classes
- Produces: a viewport-contained Workspace grid with `.tj-workspace__conversation` as its only vertical scroll region

- [ ] **Step 1: Write a failing computed-style layout test**

Create `WorkspacePage.layout.test.tsx`. Load `workbench.css?inline` into a `<style>` element, render `AppShell` with `WorkspacePage`, and assert the browser-facing CSS contract:

```tsx
import workbenchCss from '@/app/theme/workbench.css?inline'

it('contains the workspace and gives vertical overflow to the conversation only', () => {
  const style = document.createElement('style')
  style.textContent = workbenchCss
  document.head.append(style)

  render(
    <AppProviders>
      <AppShell content={<WorkspacePage />} />
    </AppProviders>,
  )

  const workspace = document.querySelector<HTMLElement>('.tj-workspace')!
  const inner = document.querySelector<HTMLElement>('.tj-workspace__inner')!
  const conversation = document.querySelector<HTMLElement>('.tj-workspace__conversation')!
  const composer = document.querySelector<HTMLElement>('.tj-workspace__composer')!

  expect(getComputedStyle(document.querySelector('.tj-app-shell')!).overflow).toBe('hidden')
  expect(getComputedStyle(document.querySelector('.tj-main-shell')!).display).toBe('grid')
  expect(getComputedStyle(document.querySelector('.tj-main-content')!).minHeight).toBe('0')
  expect(getComputedStyle(workspace).height).toBe('100%')
  expect(getComputedStyle(workspace).overflow).toBe('hidden')
  expect(getComputedStyle(inner).display).toBe('grid')
  expect(getComputedStyle(inner).minHeight).toBe('0')
  expect(getComputedStyle(conversation).minHeight).toBe('0')
  expect(getComputedStyle(conversation).overflowY).toBe('auto')
  expect(getComputedStyle(composer).position).toBe('static')

  style.remove()
})
```

Use `afterEach(cleanup)` or the repository's existing test setup so the injected stylesheet cannot leak into other tests.

- [ ] **Step 2: Run the layout test and verify RED**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.layout.test.tsx`

Expected: FAIL because the current Workspace uses `min-height`, the inner frame uses flexbox, the conversation does not own vertical overflow, and the composer is sticky.

- [ ] **Step 3: Remove redundant heading copy**

In `WorkspacePage.tsx`, remove only the eyebrow paragraph:

```tsx
<p className="tj-workspace__eyebrow">{t('workspace.eyebrow')}</p>
```

Keep the `h1`, its `workspace-title` id, and the New session button.

- [ ] **Step 4: Implement the desktop viewport grid**

Update `workbench.css` so the application shell owns the viewport, its main column allocates the 64px top bar and remaining content height, and the Workspace fills that content row:

```css
.tj-app-shell {
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  overflow: hidden;
}
.tj-main-shell {
  min-width: 0;
  min-height: 0;
  display: grid;
  grid-template-rows: 64px minmax(0, 1fr);
}
.tj-main-content {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.tj-workspace {
  box-sizing: border-box;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  padding: 24px 40px 20px;
}
.tj-workspace__inner {
  width: 100%;
  max-width: 900px;
  height: 100%;
  min-height: 0;
  margin: 0 auto;
  display: grid;
  grid-template-rows: auto auto auto minmax(0, 1fr) auto;
}
.tj-workspace__conversation {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 8px 18px 16px;
  scrollbar-gutter: stable;
}
.tj-workspace__composer {
  position: static;
  padding-top: 10px;
  background: linear-gradient(to bottom, transparent, var(--tianji-canvas) 10px);
}
```

Compact the heading and context without changing their horizontal information hierarchy: reduce the heading bottom margin, use a 24px title, and reduce context block padding so the conversation receives most of the available height.

- [ ] **Step 5: Implement the mobile height contract**

Within the existing mobile media queries, change `.tj-app-shell` from a block layout to a two-row grid: automatic-height global navigation followed by `minmax(0, 1fr)`. Keep `.tj-main-shell` as a two-row grid with the existing 52px top bar followed by `minmax(0, 1fr)` content. Retain the Workspace five-row grid and scroll ownership, reduce mobile padding and heading/context gaps, keep the `h1` legible at 20px or larger, and do not reintroduce `flex: none` or sticky composer positioning.

Do not add pixel estimates for mobile navigation height or JavaScript viewport measurement.

- [ ] **Step 6: Run the layout and Workspace tests and verify GREEN**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.layout.test.tsx src/pages/workspace/WorkspacePage.test.tsx`

Expected: PASS.

- [ ] **Step 7: Commit the contained layout**

```bash
git add web/src/pages/workspace/WorkspacePage.layout.test.tsx web/src/pages/workspace/WorkspacePage.tsx web/src/app/theme/workbench.css
git commit -m "fix: keep workspace controls visible"
```

### Task 3: Full and Visual Verification

**Files:**
- Modify only files required to correct failures found by verification.

**Interfaces:**
- Consumes: completed Workspace layout and connection-banner behavior
- Produces: verified desktop and mobile interaction with no regressions

- [ ] **Step 1: Run the complete automated suite**

Run from `web/`:

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Expected: all commands exit 0 with no warnings promoted to failures.

- [ ] **Step 2: Verify desktop layout in the local preview**

At a desktop viewport such as 1440x900, open `/workspace`, inject or create enough message rows to overflow the conversation, then compare bounding rectangles and scroll positions before and after scrolling `.tj-workspace__conversation`.

Expected: title, New session, Environment, Scope, and composer bounding rectangles remain unchanged; the conversation `scrollTop` changes; document `scrollY` remains 0; no terminal alert is present.

- [ ] **Step 3: Verify mobile layout in the local preview**

At a mobile viewport such as 390x844, repeat the long-conversation scroll check.

Expected: the fixed Workspace controls remain visible, the conversation receives the available middle height, only it scrolls, text does not overlap, and the document has no unnecessary vertical scrollbar.

- [ ] **Step 4: Inspect desktop and mobile screenshots**

Capture both viewports and check that the compact heading/context treatment still matches the Agentic design system, message content is not hidden under the composer, and scrollbars appear only when content overflows.

- [ ] **Step 5: Commit any verification corrections**

If verification required code changes, repeat the focused and full verification commands before committing:

```bash
git add web/src/app/theme/workbench.css web/src/pages/workspace/WorkspacePage.tsx web/src/pages/workspace/WorkspacePage.layout.test.tsx web/src/pages/workspace/WorkspacePage.test.tsx web/src/pages/workspace/ui/ConnectionBanner.tsx
git commit -m "fix: refine workspace viewport layout"
```
