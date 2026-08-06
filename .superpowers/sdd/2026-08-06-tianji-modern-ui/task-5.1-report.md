# Task 5.1 Report — residual hard-coded visual cleanup

## Scope and outcome

Task 5.1 removed residual hard-coded visual decisions from production `.tsx`,
`.ts`, and `.css` files while preserving behavior and i18n. It also resolved
all four deferred minor findings in the SDD ledger:

- `OperationSlip` headers without detail content no longer expose button,
  focus, or expanded-state semantics.
- Pending `ApprovalGate` instances no longer interpolate the undefined CSS
  module key `approvalGate--pending`.
- The misleading `gridAutoFill` / `--tianji-grid-auto-fill` names are now
  `gridFraction` / `--tianji-grid-fraction`.
- `MessageComposer` explicitly verifies the legacy IME `keyCode=229` fallback,
  including that default behavior remains available.

The unrelated pre-existing change to `task-1.2-report.md` was excluded from
every diff, staging, and commit operation.

## TDD evidence

### `OperationSlip` no-detail semantics

- RED: `npm test -- --run src/pages/workspace/ui/OperationSlip.test.tsx`
  failed 1/2 because the no-detail header still had `role="button"`.
- GREEN: after conditionally omitting `role`, `tabIndex`, and `aria-expanded`,
  the same command passed 2/2.

### `ApprovalGate` pending class

- The first candidate assertion (`not.toHaveClass('undefined')`) passed under
  Vitest's CSS-module proxy and was discarded because it did not catch the
  regression.
- RED: the replacement observable contract, “pending gate has only its base
  class,” failed 1/6 because the undefined module lookup produced a second
  token under the test proxy.
- GREEN: pending gates now use an empty modifier and the focused suite passed
  6/6.

### Grid fraction naming

- RED: `npm test -- --run src/app/theme/theme.test.ts` failed 1/9 because
  `--tianji-grid-fraction` and `layoutTokens.gridFraction` did not exist.
- GREEN: the token, CSS-variable bridge, and three CSS consumers were renamed;
  the focused suite passed 9/9.

### `MessageComposer` legacy IME fallback

- The new assertion initially passed because the production guard was already
  correct, as the deferred finding anticipated.
- Mutation RED: temporarily removing `event.keyCode !== 229` made the focused
  suite fail 1/6: `fireEvent.keyDown` returned `false`, proving Enter default
  handling was prevented by the send branch.
- Restore GREEN: restoring the guard made the focused suite pass 6/6 and
  verified `legacyImeEnter === true`, `composingEnter.defaultPrevented ===
  false`, and no send call.

### Responsive breakpoint tokenization

- RED: the focused workspace test failed 1/12 because a matching `1279px`
  media query did not add a stacked-layout class.
- GREEN: the breakpoint now derives from reusable `wideLayoutMinWidth: 1280`
  and a media-query subscription; the focused suite passed 12/12.
- A subsequent lint run identified an unnecessary synchronous state update in
  the effect. The lazy initializer already supplied the current state, so that
  redundant update was removed; focused test, typecheck, and lint all passed.

## Visual cleanup

- Replaced all `ApprovalGate` literal font sizes, font weight, line heights,
  and border dimensions with shared variables.
- Normalized `markdown.css` font family, type size, line height, colors,
  radii, borders, and spacing to the shared token bridge. Highlight.js theme
  colors remain the documented permitted exception; none were surfaced by the
  scan because they are not present in this stylesheet.
- Removed all non-`none` letter-spacing decisions and the now-unused
  `letterSpacingNormal` token/variable.
- Tokenized responsive, table-column, drawer, and structural-zero TSX values.
  Table columns use three reusable width tiers; table horizontal overflow uses
  the structural `max-content` keyword rather than a summed magic width.
- Preserved ordinary structural keywords such as `transparent`, `100%`, and
  Ant Design semantic size names (`small`, `middle`, `default`) as literals.

## Required scans and triage

All commands ran from `web/`.

### Color

```bash
grep -rEn "#[0-9a-fA-F]{3,8}\\b" src/ --include='*.tsx' --include='*.ts' --include='*.css' \
  | grep -v "tokens.ts" \
  | grep -v "tokens.test.ts" \
  | grep -v "\\.test\\." \
  | grep -v "spec\\|stories"
```

Result: no output (pipeline status 1). Hex values remain only in the token
source and test fixtures excluded by the command. No exception required.

### Font family

```bash
grep -rEn "fontFamily|font-family" src/ --include='*.tsx' --include='*.ts' --include='*.css' \
  | grep -v "tokens.ts" \
  | grep -v "theme.ts" \
  | grep -v "var(--tianji-font" \
  | grep -v "\\.test\\."
```

Result: no output (pipeline status 1). The markdown monospace literal was
replaced by `var(--tianji-font-mono)`.

### Letter spacing / uppercase labels

```bash
grep -rEn "letter-spacing|text-transform" src/ --include='*.tsx' --include='*.css'
```

Result: exactly one output,
`RunContextRail.module.css: text-transform: none;`. This is the explicitly
allowed exception. All five zero letter-spacing declarations were removed.

### Spacing

```bash
grep -rEn "padding:|margin:|gap:" src/ --include='*.tsx' --include='*.css' \
  | grep -E "[0-9]+px" \
  | grep -vE "\\b(0|4|8|12|16|20|24|32|40|48|64|80)px\\b"
```

Result: no output (pipeline status 1). The former markdown `6px 10px`
declaration and all additional raw markdown spacing were migrated to the
approved scale. There are no remaining spacing exceptions.

### Broad binding-decision scans

The following additional scans all returned no output (status 1):

```bash
rg --pcre2 -n --glob '*.css' '(?<![-[:alnum:]_])(?:[0-9]+(?:\\.[0-9]+)?)(?:px|rem|em|vh|vw)\\b' src
rg -n --glob '*.{css,tsx,ts}' '(#[0-9a-fA-F]{3,8}\\b|rgba?\\(|hsla?\\()' src | grep -v 'tokens.ts' | grep -v 'tokens.test.ts' | grep -v '\\.test\\.'
rg -n --glob '*.{css,tsx,ts}' '(font-size|font-weight|line-height|letter-spacing):\\s*[0-9.]+' src | grep -v 'tokens.ts' | grep -v 'tokens.test.ts' | grep -v '\\.test\\.'
rg -n --glob '*.tsx' '(width: [0-9]|height: [0-9]|size=\\{[0-9]|gap: [0-9]|padding: [0-9]|margin: [0-9]|fontSize: [0-9]|lineHeight: [0-9]|borderRadius: [0-9])' src | grep -v '\\.test\\.'
rg -n 'approvalGate--pending|gridAutoFill|grid-auto-fill|letterSpacingNormal|letter-spacing-normal' src
```

Triage: ordinary keywords and percentages are structural, not visual token
escape hatches. Token literals remain centralized in `tokens.ts`; test pixels
remain assertions/fixtures. No component-specific one-use token was added.

## Files changed

- Theme/token bridge: `tokens.ts`, `theme.ts`, `theme.test.ts`.
- Cross-cutting CSS: `AppHeader.module.css`,
  `PrimaryNavigation.module.css`, `ApprovalGate.module.css`,
  `WorkspacePage.module.css`, `RunContextRail.module.css`,
  `EmptyState.module.css`, `KeyValueList.module.css`,
  `PageHeader.module.css`, `markdown.css`.
- Behavior/components/tests: `ApprovalGate.tsx`, `ApprovalGate.test.tsx`,
  `SkillVersionTable.tsx`, `SkillAdministration.tsx`, `WorkspacePage.tsx`,
  `WorkspacePage.test.tsx`, `MessageComposer.test.tsx`, `OperationSlip.tsx`,
  `OperationSlip.test.tsx`, `RunContextRail.tsx`.

## Verification

Focused verification:

- Deferred bundle: 4 files passed, 23 tests passed.
- Workspace responsive suite: 1 file passed, 12 tests passed.
- Skill table + workspace bundle: 2 files passed, 17 tests passed.

Fresh required trio:

```text
npm run typecheck
  tsc -b --pretty false
  exit 0

npm run lint
  eslint . --max-warnings 0
  exit 0

npm test -- --run
  Test Files  38 passed (38)
  Tests       192 passed (192)
  Duration    13.66s
  exit 0
```

`git diff --check` produced no output.

## Self-review

- Reviewed the complete scoped diff, not just the scan hits.
- Confirmed behavior and translations are unchanged apart from the requested
  accessibility/responsive class contracts.
- Confirmed the no-detail slip loses all misleading interactive semantics but
  detailed slips retain keyboard/click toggling.
- Confirmed pending/approved/rejected approval gates retain their intended
  warning/success/error borders.
- Confirmed every new token is reused semantically: responsive minimum,
  reusable table column tiers, existing context rail plus spacing for drawer.
- Confirmed the unrelated dirty `task-1.2-report.md` remains unstaged.

## Commit

Implementation commit hash: `f4458cd`.

## Concerns

None.

## Fix Round 1

### Findings addressed

1. Replaced `ExecutorConnections`' raw nested `scroll={{ x: 760 }}` with
   `layoutTokens.compactTableScrollWidth` and extended scan coverage to nested
   dimension/style props.
2. Replaced the breakpoint arithmetic expression
   ``${layoutTokens.wideLayoutMinWidth - 1}px`` with the exact token-valued
   `(min-width: 1280px)` query and inverted the match for stacked layouts.
3. Replaced production unitless zero margin/padding values in
   `ApprovalGate.module.css`, `markdown.css`, and `workbench.css` with the
   existing `--tianji-zero` bridge. Structural keywords and unrelated numeric
   syntax were left literal.
4. Restored `SkillVersionTable`'s prior numeric horizontal scroll behavior via
   `layoutTokens.detailTableScrollWidth` instead of `max-content`.

The review's minor observations concerning subscription-depth coverage,
drawer-width semantic coupling, and OperationSlip pointer affordance remain
deferred as directed.

### Documentation check

Current Ant Design 6.5.0 documentation was fetched through Context7
(`/ant-design/ant-design/6.5.0`). It confirms that `Table.scroll.x` accepts a
number or `max-content`, and recommends a fixed numeric/percentage value for
controlled horizontal scrolling. That supports restoring the previous numeric
contracts instead of retaining the behavior-changing keyword.

### TDD RED/GREEN evidence

#### Numeric table scroll behavior

- RED command:
  `npm test -- --run src/entities/skill/ui/SkillVersionTable.test.tsx src/features/executor-administration/ui/ExecutorConnections.test.tsx`.
- Result: 1/2 files failed, 1/9 tests failed. The real rendered skill table
  reported `width: max-content` instead of the independently specified
  `width: 880px`. The executor table's new `760px` assertion passed, confirming
  existing runtime behavior while exposing its raw production source value.
- GREEN: after adding reusable compact/detail table-scroll tokens and wiring
  both components to them, the same command passed 2/2 files and 9/9 tests.

#### Exact breakpoint query without subtraction

- RED command: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`.
- Result: 1/12 tests failed. The captured call was
  `(max-width: 1279px)`, not the required `(min-width: 1280px)`.
- GREEN: after querying the shared minimum directly and inverting the returned
  wide-layout match for `stackedLayout`, the suite passed 1/1 files and 12/12
  tests. The below-breakpoint rendered layout retained its stacked modifier.

The unitless-zero replacements are mechanical, behavior-preserving CSS token
migrations and were verified by scans rather than source-text tests.

### Enhanced scan commands and results

All commands ran from `web/`.

Nested numeric dimension/style properties:

```bash
rg -n --glob '*.{tsx,ts}' \
  '(scroll|style|styles|bodyStyle|rootStyle|size|width|height|minWidth|maxWidth|minHeight|maxHeight)\s*=\s*\{?\{[^}\n]*(x|y|width|height|minWidth|maxWidth|minHeight|maxHeight|size)?\s*:\s*[0-9]+' \
  src | grep -v '\.test\.'
```

Result: no output (status 1). This scan covers the `scroll={{ x: 760 }}` shape
missed by the first pass.

Unitless zero spacing:

```bash
rg -n --glob '*.css' \
  '^\s*(padding|padding-(top|right|bottom|left|block|inline)(-(start|end))?|margin|margin-(top|right|bottom|left|block|inline)(-(start|end))?|gap|row-gap|column-gap):[^;]*(^|[[:space:]])0([[:space:];]|$)' \
  src
```

Result: no output (status 1). Twelve former results were reviewed and migrated:
four in `ApprovalGate.module.css`, six in `markdown.css`, and two reset values
in `workbench.css`.

Arithmetic in interpolated production dimensions:

```bash
rg -n --glob '*.{tsx,ts}' \
  '\$\{[^}]*[+*/-]\s*[0-9]+[^}]*\}(px|rem|em|vh|vw)' \
  src | grep -v '\.test\.'
```

Result: no output (status 1).

The original color, font, and off-scale pixel-spacing commands, plus the broad
CSS dimension/color/numeric-typography and deferred-symbol scans, all returned
no output (status 1). The label scan returned only
`RunContextRail.module.css: text-transform: none;`, the permitted exception.

### Files changed

- `web/src/app/theme/tokens.ts`
- `web/src/app/theme/workbench.css`
- `web/src/entities/approval/ui/ApprovalGate.module.css`
- `web/src/entities/skill/ui/SkillVersionTable.tsx`
- `web/src/entities/skill/ui/SkillVersionTable.test.tsx`
- `web/src/features/executor-administration/ui/ExecutorConnections.tsx`
- `web/src/features/executor-administration/ui/ExecutorConnections.test.tsx`
- `web/src/pages/workspace/WorkspacePage.tsx`
- `web/src/pages/workspace/WorkspacePage.test.tsx`
- `web/src/shared/ui/markdown.css`
- `.superpowers/sdd/2026-08-06-tianji-modern-ui/task-5.1-report.md`

The unrelated dirty `task-1.2-report.md` remains unstaged and excluded.

### Verification

Focused bundle after all fixes:

```text
npm test -- --run src/entities/skill/ui/SkillVersionTable.test.tsx \
  src/features/executor-administration/ui/ExecutorConnections.test.tsx \
  src/pages/workspace/WorkspacePage.test.tsx

Test Files  3 passed (3)
Tests       21 passed (21)
```

Fresh full trio:

```text
npm run typecheck
  tsc -b --pretty false
  exit 0

npm run lint
  eslint . --max-warnings 0
  exit 0

npm test -- --run
  Test Files  38 passed (38)
  Tests       192 passed (192)
  Duration    13.58s
  exit 0
```

`git diff --check` produced no output.

### Self-review

- Verified both table tests assert actual rendered table widths, so replacing a
  numeric `scroll.x` with `max-content` or another value breaks the contract.
- Confirmed the table-scroll tokens are reusable semantic tiers and preserve
  each component's prior numeric behavior exactly.
- Confirmed the workspace query contains the token value directly and has no
  subtraction; below-wide layouts still receive the stacked class.
- Reviewed every unitless zero match and changed only spacing/reset visual
  decisions, leaving structural syntax outside the scan untouched.
- Re-ran original and enhanced scans after the complete fix.
- Confirmed only the unrelated Task 1.2 report remains outside the scoped diff.

### Commit

Fix Round 1 implementation commit: `PENDING`.

### Concerns

None.
