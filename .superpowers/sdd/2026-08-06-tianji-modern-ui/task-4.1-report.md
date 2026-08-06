# Task 4.1 Report: MilestoneEmptyState composition

## Status

Implemented `MilestoneEmptyState` through the shared `PageHeader` and
`EmptyState` components while preserving its public props, milestone copy,
translated return link, and `/workspace` destination.

## Changes

- Replaced the bespoke Ant Design heading and empty-state markup with shared
  UI primitives.
- Added a render regression test for the page header, empty-state title,
  translated milestone copy, and workspace link destination.
- Made the affected router expectation explicitly target the page-level h1,
  since the shared empty state intentionally supplies a second-level heading.

## Verification

- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 38 files, 190 tests passed.

## Commit

`refactor(ui): route MilestoneEmptyState through shared UI`

## Fix Round 1

- Replaced the dangling `aria-labelledby` reference with `aria-label={title}`
  so the containing region has a self-contained accessible name.
- Restored the trailing period after the workspace return link in the action
  slot, matching the previous visible copy.
- Strengthened the render test to query the named region and verify the action
  text includes the trailing period.

Verification:

- `npm test -- --run src/shared/ui/MilestoneEmptyState.test.tsx src/app/router.test.tsx`:
  2 files, 10 tests passed.
- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 38 files, 190 tests passed.
