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
