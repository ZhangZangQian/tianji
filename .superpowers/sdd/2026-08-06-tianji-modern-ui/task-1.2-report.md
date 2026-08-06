# Task 1.2 Report: AppHeader

## Status

Implemented the text-only Tianji Modern header with a plain brand title, static API readiness indicator, authentication suffix, and locale segmented control. Legacy `tj-beam`, `tj-topbar`, inline visual styles, version/pilot label, and decorative animation were removed.

## Changes

- Rebuilt `AppHeader.tsx` around CSS-module classes and token-backed layout.
- Added `AppHeader.module.css` for the brand, status, static dot, and action spacing.
- Extended CSS variable mirroring with the typography values consumed by the header.
- Added a regression test for the modern brand and status class contract while preserving title, readiness, locale persistence, and unauthenticated behavior tests.

## Verification

- `npm test -- --run src/app/layout/AppHeader.test.tsx`: 1 file, 3 tests passed.
- `npm run typecheck`: passed.
- `npm run lint`: passed.
- `npm test -- --run`: 26 files, 129 tests passed.

## Commit

`feat(layout): simplify AppHeader to brand text + status + locale`

## Concerns

None identified in the requested scope.
