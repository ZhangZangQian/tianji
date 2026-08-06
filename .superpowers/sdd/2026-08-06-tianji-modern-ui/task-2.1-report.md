# Task 2.1 Report: PageHeader

## Status

Implemented the shared `PageHeader` component for consistent page titles,
optional subtitles, breadcrumbs, and primary actions.

## Changes

- Added `PageHeader.tsx` with the specified public props and conditional
  rendering behavior.
- Added token-only PageHeader CSS; it contains no raw CSS values.
- Extended typography and layout tokens plus the CSS-variable bridge for the
  font sizes, weights, line heights, zero values, and flex structural values
  PageHeader consumes.
- Added real rendering tests for title, subtitle, action, breadcrumb, and
  omitted subtitle behavior, plus bridge coverage for the new variables.

## TDD Evidence

- RED: `npm test -- --run src/shared/ui/PageHeader.test.tsx` failed because
  `./PageHeader` did not exist.
- RED: `npm test -- --run src/app/theme/theme.test.ts` failed because the new
  token-backed CSS variables were absent.
- GREEN: the combined focused component and theme tests passed (10 tests).

## Verification

- `npm test -- --run src/shared/ui/PageHeader.test.tsx src/app/theme/theme.test.ts src/app/theme/tokens.test.ts`: 3 files, 18 tests passed.
- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 28 files, 139 tests passed.

## Commit

`feat(ui): add standardized PageHeader component`

## Concerns

None identified in the requested scope. The pre-existing
`task-1.2-report.md` worktree change was intentionally left unmodified.

## Fix Round 1

Removed the unused `--tianji-text-xs` CSS-variable bridge entry. PageHeader
does not consume that token, so retaining it would add an unneeded untested
mirrored value.

- `npm test -- --run src/shared/ui/PageHeader.test.tsx src/app/theme/theme.test.ts`: 2 files, 10 tests passed.
- `npm run typecheck && npm run lint && npm test -- --run`: passed; 28 files, 139 tests.
