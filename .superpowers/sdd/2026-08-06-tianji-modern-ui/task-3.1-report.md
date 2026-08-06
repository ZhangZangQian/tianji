# Task 3.1 Report: WorkspacePage top-level layout

## Status

Implemented the WorkspacePage shell with the shared PageHeader and a
CSS-module two-column workspace layout.

## Changes

- Replaced the inline-styled title block and Ant Design Flex layout with the
  requested PageHeader, main-content container, and context-rail grid.
- Kept all hooks, handlers, stream subscription behavior, approval/cancellation
  flow, error handling, and i18n keys unchanged.
- Moved token-entry styling into `WorkspacePage.module.css`; styles use theme
  variables only.
- Added generic compact text-control token bridges and a reusable focus shadow
  token, with corresponding token and CSS-variable tests.
- Added a behavior-level workspace test proving the page heading is supplied by
  the shared page-header landmark; it does not inspect implementation styles.

## TDD Evidence

- RED: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx` failed
  because the title was not in a header landmark.
- RED: `npm test -- --run src/app/theme/theme.test.ts` failed because reusable
  compact-control CSS variables were not exposed.
- GREEN: `npm test -- --run src/app/theme/tokens.test.ts src/app/theme/theme.test.ts src/pages/workspace/WorkspacePage.test.tsx`
  passed with 30 tests.

## Verification

- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 31 files, 158 tests passed.
- `git diff --check`: passed.
- Scope review: no old `Flex`, inline style props, or legacy workspace visual
  variables remain in the page shell. `task-1.2-report.md` was left unchanged
  and unstaged.

## Commit

`feat(workspace): adopt PageHeader and grid layout`

## Review Follow-up (Round 1/5)

- Replaced the dangling `aria-labelledby` reference with a localized section
  name, and extended the workspace behavior test to verify the named region.
- Removed the non-standard fourth `shadowTokens.focus` tier and its CSS
  variable. The token field retains its accent border on focus and the browser
  default outline for visible keyboard focus.
- Removed the single-use flex-shrink bridge and used the existing structural
  `--tianji-flex-shrink` token.
- Added CSS-variable assertions for all retained compact-control dimensions,
  including block and inline padding.

### Verification

- `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx src/app/theme/theme.test.ts src/app/theme/tokens.test.ts`: 30 tests passed.
- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 31 files, 158 tests passed.
- `git diff --check`: passed.
