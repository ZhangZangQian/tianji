# Task 3.7 Report — MessageComposer visual rebuild

## Implementation

Rebuilt `MessageComposer` as a CSS-module input card. The command-prompt chevron,
legacy global classes, inline visual styles, and glowing focus ring are removed.
The card now changes only its border color when focus is within it; the textarea
keeps its native focus outline for keyboard accessibility.

The public component contract remains unchanged: controlled `draft`, ref forwarding,
draft updates, send/cancel callbacks, disabled and loading state, and translated copy
are all preserved. Plain Enter sends a non-empty enabled draft, Shift+Enter retains a
newline, and Enter during IME composition does not send.

## Files

- Modified: `web/src/pages/workspace/ui/MessageComposer.tsx`
- Added: `web/src/pages/workspace/ui/MessageComposer.module.css`
- Added: `web/src/pages/workspace/ui/MessageComposer.test.tsx`

## TDD evidence

### RED

Added focused `MessageComposer` behavior tests, then ran:

```bash
cd web && npm test -- --run src/pages/workspace/ui/MessageComposer.test.tsx
```

Observed the expected behavioral failure before implementation:

```text
MessageComposer > keeps Shift+Enter and IME composition Enter available for new lines
expected "vi.fn()" to not be called at all, but actually been called 1 times
```

This demonstrated that the previous plain-Enter handler incorrectly submitted while
an IME composition was active.

### GREEN

Added the CSS-module implementation and guarded Enter handling with
`!event.nativeEvent.isComposing` and `event.keyCode !== 229`, then ran:

```bash
cd web && npm test -- --run src/pages/workspace/ui/MessageComposer.test.tsx
```

Result:

```text
Test Files  1 passed (1)
Tests  6 passed (6)
```

## Full verification

Ran:

```bash
cd web && npm run typecheck && npm run lint && npm test -- --run
```

Result:

```text
typecheck: passed
lint: passed
Test Files  37 passed (37)
Tests  189 passed (189)
```

## Self-review

- Exact component props and controlled-value behavior are retained.
- Send button and Enter reject empty/whitespace-only drafts; disabled state prevents
  keyboard submission.
- Shift+Enter and IME composition are not intercepted.
- `sending` and `cancelling` remain connected to Ant Design loading controls; cancel
  remains disabled when unavailable or pending.
- Hint, shortcuts, labels, and button text continue to use i18n keys.
- CSS visual values use existing Tianji tokens; structural CSS keywords remain local.
- The component uses only `var(--tianji-shadow-rest)` and no focus shadow/glow.
- No concerns remain for this task. The pre-existing
  `task-1.2-report.md` worktree modification was intentionally not included.
