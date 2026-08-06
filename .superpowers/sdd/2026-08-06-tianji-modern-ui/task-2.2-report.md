# Task 2.2 Report: StatusBadge

## Status

Implemented the shared `StatusBadge` component with its exact six-kind public
API and accessible inline status semantics.

## Changes

- Added `StatusBadge` and exported `StatusKind` with `success`, `warning`,
  `error`, `info`, `neutral`, and `running` values.
- Added deterministic kind-to-class mapping and token-only semantic CSS:
  success, warning, error, info, neutral, and running each use their specified
  foreground/background variables.
- Added `role="status"` on the inline `span` and tests covering all six
  rendered kinds, semantic classes, children, and the status role.
- Added focused `statusBadgeTokens` and a covered CSS-variable bridge so the
  compact gap, padding, text, display, and whitespace measurements remain
  token-backed without weakening the shared 4px spacing-token invariant.

## TDD Evidence

- RED: `npm test -- --run src/shared/ui/StatusBadge.test.tsx` failed because
  `./StatusBadge` did not exist.
- RED: `npm test -- --run src/app/theme/theme.test.ts` failed because the
  badge CSS-variable bridge entries were absent.
- Review-fix RED: the new `getByRole('status')` assertion failed before
  `role="status"` was added to the component.

## Verification

- `npm test -- --run src/shared/ui/StatusBadge.test.tsx src/app/theme/theme.test.ts src/app/theme/tokens.test.ts`: 3 files, 21 tests passed.
- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 29 files, 147 tests passed.
- `git diff --check`: passed.
- Independent read-only review: approved after the accessibility fix; no
  Critical or Important issues remain.

## Commit

`34262f8 feat(ui): add StatusBadge component with six semantic kinds`

## Concerns

None identified in the requested scope. The pre-existing
`task-1.2-report.md` worktree change was intentionally left unmodified.

## Fix Round 1

Replaced the badge's off-scale 6px gap and 2px block padding with the legal
4px `spacingTokens.space1` metric. The theme bridge continues to derive its
values from `statusBadgeTokens`, and the focused token contract now enforces
the shared spacing scale.

- RED: the focused token test expected `spacingTokens.space1` for both values
  and failed against the prior 6px/2px metrics.
- `npm test -- --run src/app/theme/tokens.test.ts src/app/theme/theme.test.ts src/shared/ui/StatusBadge.test.tsx`: 3 files, 21 tests passed.
- `npm run typecheck && npm run lint && npm test -- --run`: passed; 29 files,
  147 tests.
