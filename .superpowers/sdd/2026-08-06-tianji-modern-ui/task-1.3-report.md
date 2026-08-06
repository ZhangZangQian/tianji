# Task 1.3 Report: PrimaryNavigation

## Status

Implemented the token-driven primary navigation refresh.

## Changes

- Replaced the Big Dipper brand mark and hand-drawn dashboard SVG with the
  translated `header.appTitle` text brand.
- Replaced all navigation and collapse icons with `@ant-design/icons`.
- Added optional `pendingApprovals` support with an amber count badge while
  expanded and an accessible dot indicator while collapsed.
- Moved navigation layout and visual styling into
  `PrimaryNavigation.module.css`, using the shared `--tianji-*` variables.
- Preserved route links, selected route state, i18n labels, and collapse
  behavior.

## TDD Evidence

- RED: the new focused navigation suite failed 3/3 against the legacy
  component because the translated brand and approval indicators were absent.
- GREEN: `npm test -- --run src/app/layout/PrimaryNavigation.test.tsx` passed
  all 3 tests after implementation.

## Verification

- `npm run typecheck`: passed.
- `npm run lint`: passed with `--max-warnings 0`.
- `npm test -- --run`: 27 test files, 133 tests passed.
- `git diff --check`: passed.

## Concerns

None identified in the requested scope.

## Round 1/5 Review Fix

### Root Cause

Ant Design hides `.ant-menu-title-content` when the menu is collapsed. The
initial approval dot lived inside that wrapper, so it remained in the DOM but
was not visible.

### Change

Moved the collapsed dot into the approval icon slot, added a token-backed
positioned icon wrapper, and exposed the dot as a `status` role with a
translated accessible name built from existing i18n keys.

### TDD Evidence

- RED: the strengthened test failed because no visible status indicator existed
  outside the collapsed title wrapper.
- GREEN: the focused suite passed all 3 tests after relocating the indicator.

### Verification

- `npm run typecheck`: passed.
- `npm run lint`: passed with `--max-warnings 0`.
- `npm test -- --run`: 27 test files, 133 tests passed.
