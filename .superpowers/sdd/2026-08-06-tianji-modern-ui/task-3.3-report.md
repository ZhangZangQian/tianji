# Task 3.3 Report: MessageTimeline

## Status

Rebuilt `MessageTimeline` around the shared `EmptyState` and a token-only CSS
module. The Big Dipper SVG mark, custom SVG agent avatar, and animated waiting
cursor are removed while timeline ordering, Markdown rendering, approval/tool
items, i18n, and optional suggestion handling remain intact.

## Changes

- Replaced the custom empty section with `EmptyState`, retaining all three
  localized suggestions and the no-op fallback when `onSuggestion` is omitted.
- Replaced decorative avatars with accessible-message rows containing flat U
  and T letter avatars; user message text retains its dark inverted bubble and
  agent message text remains on the surrounding surface.
- Replaced `tj-*` timeline classes and `tj-think` animation markup with
  `MessageTimeline.module.css` and the specified `msgTimeline` / `msgRow`
  class family.
- Preserved `sortTimeline` ordering and existing `OperationSlip`,
  `ApprovalGate`, waiting-copy, and MarkdownMessage behavior.
- Added reusable generic theme bridge values for row reversal, wrapping, full
  width, inline-block display, pointer cursor, and transparent borders so the
  module contains no raw visual or structural literals.
- Updated behavior tests to prove a selected localized suggestion reaches its
  callback and that user and agent messages render their U/T avatars while
  Markdown still renders correctly.

## Files Changed

- `web/src/pages/workspace/ui/MessageTimeline.tsx`
- `web/src/pages/workspace/ui/MessageTimeline.module.css`
- `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- `web/src/app/theme/tokens.ts`
- `web/src/app/theme/theme.ts`
- `web/src/app/theme/theme.test.ts`

## TDD Evidence

- RED: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx`
  failed as expected with 2 failures out of 4 tests. The new suggestion test
  could not find the asserted new localized prompt behavior, and the agent
  avatar assertion found the legacy SVG rather than the T letter.
- GREEN: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx src/app/theme/theme.test.ts`
  passed: 2 files, 13 tests.

## Verification

Fresh final verification from `web/`:

- `npm run typecheck`: passed.
- `npm run lint`: passed with zero warnings.
- `npm test -- --run`: 33 files, 172 tests passed.
- `git diff --check`: passed before staging the implementation commit.

## Self-Review and Concerns

- Checked that all timeline items are still rendered from `sortTimeline` in
  their original branch order, with tool calls and approvals untouched.
- Checked that an empty text message still renders the localized waiting
  semantics without a visual cursor or animation.
- Checked that the CSS uses bridged tokens only and the avatar dimensions use
  the existing 32px spacing token, avoiding an off-scale metric.
- The supplied brief's illustrative 28px avatar and 6px suggestion padding
  conflict with the global permitted 4px spacing scale. The implementation
  uses the closest legal token-backed values (32px and 8px) rather than adding
  a component-specific escape hatch.
- The unrelated pre-existing
  `.superpowers/sdd/2026-08-06-tianji-modern-ui/task-1.2-report.md` edit was
  left unstaged and unmodified.

## Commit

Implementation: `ac5bd8c feat(workspace): rebuild MessageTimeline with shared EmptyState`

## Review Fix Round 1/5

Removed the six single-use keyword theme bridges introduced with the initial
timeline CSS: row reversal, wrapping, full width, inline-block display, pointer
cursor, and transparent border color now use ordinary CSS keywords directly.
They are structural CSS language values rather than reusable design values;
all actual colors, sizes, spacing, radii, and typography remain token-backed.

- Focused verification: `npm test -- --run src/app/theme/theme.test.ts src/pages/workspace/ui/MessageTimeline.test.tsx`
  passed: 2 files, 13 tests.
- Full verification: `npm run typecheck`, `npm run lint`, and
  `npm test -- --run` passed: 33 files, 172 tests.
- `git diff --check` passed.
