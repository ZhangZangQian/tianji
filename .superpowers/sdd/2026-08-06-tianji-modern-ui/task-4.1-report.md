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
