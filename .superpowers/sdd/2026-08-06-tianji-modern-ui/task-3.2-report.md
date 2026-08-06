# Task 3.2 Report: RunDeck

## Status

Rebuilt the workspace RunDeck with the shared StatusBadge and a token-only CSS module. The legacy run identifier, `tj-*` classes, trace-tape treatment, and node animation are removed.

## Changes

- Added semantic `StatusKind` output to `toneForStatus` while preserving every existing workspace-status branch:
  - `waiting-approval` → `warning`
  - `streaming` / `cancellation-requested` → `running`
  - `completed` / `failed` / `cancelled` → `success`
  - all remaining statuses → `neutral`
- Replaced the old status pill with `StatusBadge`, scope chips, and a static phase track with accent-filled completed nodes.
- Added RunDeck and run-state regression tests, including phase visibility, done-only checks, authentication-gated reset action, and every status mapping.

## Verification

- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 33 files, 172 tests passed.

## Commit

`feat(workspace): rebuild RunDeck with StatusBadge and clean phase track`
