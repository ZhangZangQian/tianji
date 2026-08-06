# Task 3.6 Report: RunContextRail

## Status

Rebuilt `RunContextRail` as a token-backed context card using shared
`StatusBadge` and `KeyValueList` primitives without changing its state
contract, localized content, or compact drawer behavior.

## Changes

- Replaced legacy telemetry, SSE beam, large monospace readings, and inline
  styles with a local CSS module.
- Rendered run and pending-approval states through `StatusBadge`.
- Rendered budget/elapsed and operation outcome through `KeyValueList` while
  preserving finite-number fallbacks, labels, and values.
- Kept activity input order, title formatting, evidence rendering, and every
  existing i18n key intact.
- Added integration rendering coverage for statuses/counts, ordered activity
  detail, and labeled budget/operation metadata.

## TDD and Verification

- RED: `npm test -- --run src/pages/workspace/ui/RunContextRail.test.tsx`
  failed against the legacy status and metadata presentation.
- GREEN and final verification: `npm run typecheck`, `npm run lint`, and
  `npm test -- --run` completed successfully (36 files, 182 tests).
- `git diff --check` completed successfully.

## Scope

The unrelated `task-1.2-report.md` modification remains unstaged and
untouched.

## Review Fix Round 1

- Restored the legacy metadata-label behavior: missing or non-finite budget
  readings now show `workspace.notReported`; interpolation runs only for finite
  values.
- Clarified direct `StatusBadge` semantics: completed is success, failed is
  error, cancelled is neutral, with waiting, running, and default mappings
  unchanged.
- Added regression cases for non-finite budget readings plus failed and
  cancelled status tones.
