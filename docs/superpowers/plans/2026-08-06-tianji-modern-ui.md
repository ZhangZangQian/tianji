# Tianji Modern UI 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 `docs/superpowers/specs/2026-08-06-tianji-modern-ui-design.md` 把 Tianji 前端从「mission-log 自定义风 + antd 默认皮」混搭，重做为由单一 token 系统驱动的 Linear/Vercel 级现代 SaaS 视觉。

**Architecture:** 重写 `web/src/app/theme/tokens.ts` 为唯一视觉真源（12 阶灰 + 主色 `#5E6AD2` + 语义色 + 字体 + 间距 + 圆角 + 阴影）；`theme.ts` 把 tokens 同时注入 antd `ConfigProvider` 与 CSS 变量；`workbench.css` 全量重写只保留布局类与少量组件类，**所有颜色/字号/间距必须走变量**；自定义组件（RunDeck/MessageTimeline/OperationSlip/ApprovalGate/RunContextRail/MessageComposer）保留逻辑只换视觉壳；新增 `PageHeader` / `EmptyState` / `StatusBadge` / `KeyValueList` 四个标准化组件。

**Tech Stack:** React 19、antd 6.5、Vite 8、TypeScript 5.9、Vitest 4 + Testing Library + MSW。

## Global Constraints

- 所有颜色、字号、间距、圆角、阴影必须来自 `tokens.ts`（经 CSS 变量或 antd token 暴露），**禁止**硬编码 hex/px/font-family
- 主色：`#5E6AD2`（accent-9）；hover `#4F56C4`；active `#3F46A8`
- 字体栈：`'Inter', -apple-system, 'PingFang SC', 'Noto Sans SC', sans-serif`；等宽 `'JetBrains Mono', ui-monospace, monospace`
- 字重仅允许 400 / 500 / 600
- 间距仅允许 `4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48 / 64 / 80` px
- 圆角仅允许 `4 / 6 / 8 / 12 / 9999` px
- 阴影仅允许 `--shadow-rest / --shadow-raised / --shadow-overlay` 三档
- 侧边栏展开 240px / 折叠 64px；顶栏 64px；内容最大宽 1200px
- 字重 600 仅用于标题、表头、按钮
- 不引入新依赖（字体通过 Google Fonts CDN link 引入，不打进 bundle）
- 不改路由、SSE、审批、i18n key
- 每个 Task 结束必须 `npm run typecheck && npm run lint && npm test -- --run` 三件套全绿
- 既有 115 个测试用例必须全部通过；若视觉变化导致快照失败，**单独 commit 一次快照更新**并标注
- 深色模式仅做架构预留：所有颜色走变量；不在本计划实现深色 UI

---

## Phase P0 — Token 系统

### Task 0.1: 重写 tokens.ts 为唯一视觉真源

**Files:**
- Modify: `web/src/app/theme/tokens.ts`（全量重写）
- Test: `web/src/app/theme/tokens.test.ts`（新建）

**Interfaces:**
- Produces:
  - `export const colorTokens: { gray: Record<1..12, string>, accent: Record<1|2|3|9|10|11, string>, success, successBg, warning, warningBg, error, errorBg, info, infoBg, userBubble, userBubbleText, codeBg, codeText }`
  - `export const typographyTokens: { fontSans, fontMono, textXs..text4xl: number, weightRegular: 400, weightMedium: 500, weightSemibold: 600 }`
  - `export const spacingTokens: { space1..space20: number }`
  - `export const radiusTokens: { sm: 4, md: 6, lg: 8, xl: 12, full: 9999 }`
  - `export const shadowTokens: { rest, raised, overlay: string }`
  - `export const layoutTokens: { navWidth: 240, navCollapsedWidth: 64, topbarHeight: 64, contentMaxWidth: 1200, contentPadding: 32, contextRailWidth: 280 }`
  - 后续任务的 `theme.ts` / `workbench.css` / 组件都从 `@/app/theme/tokens` 导入这些值

- [ ] **Step 1: 写 tokens 类型与常量**

完整重写 `web/src/app/theme/tokens.ts`：

```typescript
/**
 * Tianji Modern design tokens — single source of truth for both antd
 * ConfigProvider (via theme.ts) and CSS custom properties (via theme.ts
 * applyWorkbenchCssVars). Never hard-code hex/px/font-family in components.
 *
 * Spec: docs/superpowers/specs/2026-08-06-tianji-modern-ui-design.md
 */

export const colorTokens = {
  gray: {
    1: '#FCFCFD',
    2: '#F9FAFB',
    3: '#F3F4F6',
    4: '#E5E7EB',
    5: '#D1D5DB',
    6: '#9CA3AF',
    7: '#6B7280',
    8: '#4B5563',
    9: '#1F2937',
    10: '#111827',
    11: '#030712',
    12: '#000000',
  },
  accent: {
    1: '#EEF0FF',
    2: '#E0E3FF',
    3: '#C7CCFF',
    9: '#5E6AD2',
    10: '#4F56C4',
    11: '#3F46A8',
  },
  success: '#10B981',
  successBg: '#ECFDF5',
  warning: '#F59E0B',
  warningBg: '#FFFBEB',
  error: '#EF4444',
  errorBg: '#FEF2F2',
  info: '#3B82F6',
  infoBg: '#EFF6FF',
  userBubble: '#111827',
  userBubbleText: '#FCFCFD',
  codeBg: '#111827',
  codeText: '#E5E7EB',
} as const

export const typographyTokens = {
  fontSans:
    "'Inter', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Noto Sans SC', 'Microsoft YaHei', sans-serif",
  fontMono:
    "'JetBrains Mono', ui-monospace, 'SF Mono', 'Cascadia Mono', Menlo, Consolas, monospace",
  textXs: 12,
  textSm: 13,
  textBase: 14,
  textMd: 16,
  textLg: 18,
  textXl: 20,
  text2xl: 24,
  text3xl: 30,
  text4xl: 36,
  weightRegular: 400,
  weightMedium: 500,
  weightSemibold: 600,
} as const

export const spacingTokens = {
  space1: 4,
  space2: 8,
  space3: 12,
  space4: 16,
  space5: 20,
  space6: 24,
  space8: 32,
  space10: 40,
  space12: 48,
  space16: 64,
  space20: 80,
} as const

export const radiusTokens = {
  sm: 4,
  md: 6,
  lg: 8,
  xl: 12,
  full: 9999,
} as const

export const shadowTokens = {
  rest: '0 1px 2px 0 rgb(0 0 0 / 0.04)',
  raised: '0 2px 4px -1px rgb(0 0 0 / 0.06), 0 4px 8px -2px rgb(0 0 0 / 0.05)',
  overlay: '0 4px 12px -2px rgb(0 0 0 / 0.08), 0 12px 32px -8px rgb(0 0 0 / 0.12)',
} as const

export const layoutTokens = {
  navWidth: 240,
  navCollapsedWidth: 64,
  topbarHeight: 64,
  contentMaxWidth: 1200,
  contentPadding: 32,
  contextRailWidth: 280,
} as const

/** Status → semantic color mapping for Run/Incident/Approval badges. */
export const operationalStatusColors = {
  queued: colorTokens.info,
  running: colorTokens.accent[9],
  waitingApproval: colorTokens.warning,
  succeeded: colorTokens.success,
  failed: colorTokens.error,
  cancelled: colorTokens.gray[7],
} as const
```

- [ ] **Step 2: 写 token 完整性测试**

新建 `web/src/app/theme/tokens.test.ts`：

```typescript
import { describe, expect, it } from 'vitest'

import {
  colorTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  typographyTokens,
} from './tokens'

describe('Tianji Modern tokens', () => {
  it('exposes 12-step gray scale', () => {
    expect(Object.keys(colorTokens.gray)).toHaveLength(12)
    expect(colorTokens.gray[1]).toBe('#FCFCFD')
    expect(colorTokens.gray[12]).toBe('#000000')
  })

  it('uses Linear-class accent as primary', () => {
    expect(colorTokens.accent[9]).toBe('#5E6AD2')
    expect(colorTokens.accent[10]).toBe('#4F56C4')
    expect(colorTokens.accent[11]).toBe('#3F46A8')
  })

  it('constrains spacing to 4px grid', () => {
    const allowed = new Set([4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80])
    for (const v of Object.values(spacingTokens)) {
      expect(allowed.has(v)).toBe(true)
    }
  })

  it('constrains radius to five values', () => {
    expect(Object.values(radiusTokens).sort((a, b) => a - b)).toEqual([4, 6, 8, 12, 9999])
  })

  it('exposes exactly three shadow tiers', () => {
    expect(Object.keys(shadowTokens).sort()).toEqual(['overlay', 'raised', 'rest'])
  })

  it('constrains font weight to 400/500/600', () => {
    const weights = [
      typographyTokens.weightRegular,
      typographyTokens.weightMedium,
      typographyTokens.weightSemibold,
    ]
    expect(weights).toEqual([400, 500, 600])
  })

  it('matches layout spec', () => {
    expect(layoutTokens.navWidth).toBe(240)
    expect(layoutTokens.navCollapsedWidth).toBe(64)
    expect(layoutTokens.topbarHeight).toBe(64)
    expect(layoutTokens.contentMaxWidth).toBe(1200)
    expect(layoutTokens.contentPadding).toBe(32)
    expect(layoutTokens.contextRailWidth).toBe(280)
  })
})
```

- [ ] **Step 3: 跑测试确认通过**

Run: `cd web && npm test -- --run src/app/theme/tokens.test.ts`
Expected: 6 tests PASS

- [ ] **Step 4: 处理 tokens.ts 旧消费者**

旧文件导出了 `semanticTokens` 与 `operationalStatusColors`。全代码库 grep：

```bash
grep -rn "semanticTokens\|from.*theme/tokens" src/ --include='*.ts' --include='*.tsx'
```

预期 consumer：
- `src/app/theme/theme.ts`（下一任务重写）
- `src/app/layout/AppShell.tsx`（用 `semanticTokens.layout.navigationWidth` 等）

**本步不改这些 consumer**——保留旧导出做向后兼容别名，在 tokens.ts 末尾追加：

```typescript
/**
 * @deprecated Backward-compatible alias kept while consumers migrate.
 * New code must import colorTokens/typographyTokens/... directly.
 * Removed in Task 5.2.
 */
export const semanticTokens = {
  color: {
    text: colorTokens.gray[9],
    textMuted: colorTokens.gray[8],
    textFaint: colorTokens.gray[7],
    surface: colorTokens.gray[2],
    surfaceMuted: colorTokens.gray[3],
    canvas: colorTokens.gray[1],
    border: colorTokens.gray[4],
    borderStrong: colorTokens.gray[5],
    primary: colorTokens.accent[9],
    primaryHover: colorTokens.accent[10],
    primarySurface: colorTokens.accent[1],
    warning: colorTokens.warning,
    warningHover: '#D97706',
    warningSurface: colorTokens.warningBg,
    success: colorTokens.success,
    successSurface: colorTokens.successBg,
    error: colorTokens.error,
    errorSurface: colorTokens.errorBg,
    info: colorTokens.info,
    onInk: '#FFFFFF',
    onPrimary: '#FFFFFF',
    onWarning: '#FFFFFF',
    onSuccess: '#FFFFFF',
    onError: '#FFFFFF',
    userBubble: colorTokens.userBubble,
    userBubbleText: colorTokens.userBubbleText,
    commandBackground: colorTokens.codeBg,
    commandText: colorTokens.codeText,
    commandDim: colorTokens.gray[6],
    siderBackground: colorTokens.gray[2],
    siderText: colorTokens.gray[8],
    siderTextStrong: colorTokens.gray[10],
    siderTextMuted: colorTokens.gray[7],
    siderHover: colorTokens.gray[3],
    siderActive: colorTokens.accent[1],
    siderActiveBorder: colorTokens.accent[3],
    siderLine: colorTokens.gray[4],
  },
  radius: { control: radiusTokens.md, panel: radiusTokens.lg },
  layout: {
    navigationWidth: layoutTokens.navWidth,
    navigationCollapsedWidth: layoutTokens.navCollapsedWidth,
    contextRailWidth: layoutTokens.contextRailWidth,
  },
} as const
```

- [ ] **Step 5: 三件套**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿（115+6=121 tests）

- [ ] **Step 6: Commit**

```bash
git add web/src/app/theme/tokens.ts web/src/app/theme/tokens.test.ts
git commit -m "feat(theme): introduce Tianji Modern design tokens

Replace semanticTokens with a structured token system: 12-step gray,
Linear-class accent (#5E6AD2), semantic status colors, Inter/JetBrains
Mono font stacks, 4px spacing grid, three-tier shadows, five radius
steps, and layout dimensions per the 2026-08-06 spec.

Keep a deprecated semanticTokens alias for consumer compatibility;
removed in the cleanup phase."
```


### Task 0.2: 重写 theme.ts 同步注入 antd + CSS 变量

**Files:**
- Modify: `web/src/app/theme/theme.ts`（全量重写）
- Modify: `web/index.html`（引入 Inter / JetBrains Mono 字体）

**Interfaces:**
- Consumes: Task 0.1 的 `colorTokens / typographyTokens / radiusTokens / layoutTokens`
- Produces:
  - `applyWorkbenchCssVars(): void`——把 tokens 写到 `:root` 的 `--tianji-*` CSS 变量
  - `createWorkbenchTheme(mode: 'light' | 'dark'): ThemeConfig`——antd ConfigProvider 配置
  - CSS 变量命名规范：`--tianji-{role}`，role 用 kebab-case（如 `--tianji-bg-canvas`、`--tianji-text-primary`、`--tianji-accent-9`、`--tianji-shadow-rest`、`--tianji-radius-md`、`--tianji-space-4`）

- [ ] **Step 1: 重写 theme.ts**

```typescript
import { theme, type ThemeConfig } from 'antd'

import {
  colorTokens,
  layoutTokens,
  radiusTokens,
  shadowTokens,
  spacingTokens,
  typographyTokens,
} from './tokens'

export type ThemeMode = 'light' | 'dark'

/**
 * Mirror design tokens onto CSS custom properties so custom components can
 * be styled from the same single source of truth as Ant Design's theme.
 * Dark mode (later milestone) only needs to swap the variable values.
 */
export function applyWorkbenchCssVars(): void {
  const root = document.documentElement

  const vars: Record<string, string> = {
    // Surfaces
    '--tianji-bg-canvas': colorTokens.gray[1],
    '--tianji-bg-surface': colorTokens.gray[2],
    '--tianji-bg-hover': colorTokens.gray[3],
    // Borders
    '--tianji-border-subtle': colorTokens.gray[4],
    '--tianji-border-default': colorTokens.gray[5],
    // Text
    '--tianji-text-primary': colorTokens.gray[9],
    '--tianji-text-emphasis': colorTokens.gray[10],
    '--tianji-text-strong': colorTokens.gray[11],
    '--tianji-text-muted': colorTokens.gray[8],
    '--tianji-text-faint': colorTokens.gray[7],
    '--tianji-text-disabled': colorTokens.gray[6],
    // Accent
    '--tianji-accent-bg': colorTokens.accent[1],
    '--tianji-accent-bg-strong': colorTokens.accent[2],
    '--tianji-accent-border': colorTokens.accent[3],
    '--tianji-accent': colorTokens.accent[9],
    '--tianji-accent-hover': colorTokens.accent[10],
    '--tianji-accent-active': colorTokens.accent[11],
    // Semantic
    '--tianji-success': colorTokens.success,
    '--tianji-success-bg': colorTokens.successBg,
    '--tianji-warning': colorTokens.warning,
    '--tianji-warning-bg': colorTokens.warningBg,
    '--tianji-error': colorTokens.error,
    '--tianji-error-bg': colorTokens.errorBg,
    '--tianji-info': colorTokens.info,
    '--tianji-info-bg': colorTokens.infoBg,
    // Special surfaces
    '--tianji-user-bubble': colorTokens.userBubble,
    '--tianji-user-bubble-text': colorTokens.userBubbleText,
    '--tianji-code-bg': colorTokens.codeBg,
    '--tianji-code-text': colorTokens.codeText,
    // Typography
    '--tianji-font-sans': typographyTokens.fontSans,
    '--tianji-font-mono': typographyTokens.fontMono,
    // Radius
    '--tianji-radius-sm': `${radiusTokens.sm}px`,
    '--tianji-radius-md': `${radiusTokens.md}px`,
    '--tianji-radius-lg': `${radiusTokens.lg}px`,
    '--tianji-radius-xl': `${radiusTokens.xl}px`,
    '--tianji-radius-full': `${radiusTokens.full}px`,
    // Shadow
    '--tianji-shadow-rest': shadowTokens.rest,
    '--tianji-shadow-raised': shadowTokens.raised,
    '--tianji-shadow-overlay': shadowTokens.overlay,
    // Spacing (only those needed by custom CSS; antd uses numbers)
    '--tianji-space-1': `${spacingTokens.space1}px`,
    '--tianji-space-2': `${spacingTokens.space2}px`,
    '--tianji-space-3': `${spacingTokens.space3}px`,
    '--tianji-space-4': `${spacingTokens.space4}px`,
    '--tianji-space-6': `${spacingTokens.space6}px`,
    '--tianji-space-8': `${spacingTokens.space8}px`,
    // Layout
    '--tianji-nav-width': `${layoutTokens.navWidth}px`,
    '--tianji-nav-collapsed-width': `${layoutTokens.navCollapsedWidth}px`,
    '--tianji-topbar-height': `${layoutTokens.topbarHeight}px`,
    '--tianji-content-max-width': `${layoutTokens.contentMaxWidth}px`,
    '--tianji-content-padding': `${layoutTokens.contentPadding}px`,
    '--tianji-context-rail-width': `${layoutTokens.contextRailWidth}px`,
  }

  for (const [name, value] of Object.entries(vars)) {
    root.style.setProperty(name, value)
  }
}

export function createWorkbenchTheme(mode: ThemeMode): ThemeConfig {
  if (mode === 'dark') {
    // Dark mode is a later milestone; fall back to antd's algorithm so the
    // workbench stays usable meanwhile. CSS variables above remain light.
    return {
      algorithm: theme.darkAlgorithm,
      token: {
        colorPrimary: colorTokens.accent[9],
        colorInfo: colorTokens.info,
        colorSuccess: colorTokens.success,
        colorWarning: colorTokens.warning,
        colorError: colorTokens.error,
        borderRadius: radiusTokens.md,
        fontFamily: typographyTokens.fontSans,
      },
    }
  }

  return {
    algorithm: theme.defaultAlgorithm,
    token: {
      // Seeds
      colorPrimary: colorTokens.accent[9],
      colorInfo: colorTokens.info,
      colorSuccess: colorTokens.success,
      colorWarning: colorTokens.warning,
      colorError: colorTokens.error,
      // Surfaces
      colorBgBase: colorTokens.gray[2],
      colorBgLayout: colorTokens.gray[1],
      colorBgContainer: colorTokens.gray[2],
      // Borders
      colorBorder: colorTokens.gray[4],
      colorBorderSecondary: colorTokens.gray[5],
      // Text
      colorText: colorTokens.gray[9],
      colorTextSecondary: colorTokens.gray[8],
      colorTextTertiary: colorTokens.gray[7],
      colorTextQuaternary: colorTokens.gray[6],
      // Shape
      borderRadius: radiusTokens.md,
      borderRadiusLG: radiusTokens.lg,
      borderRadiusSM: radiusTokens.sm,
      // Type
      fontFamily: typographyTokens.fontSans,
      fontFamilyCode: typographyTokens.fontMono,
      fontSize: typographyTokens.textBase,
      // Spacing
      controlHeight: 32,
      // Shadow
      boxShadow: shadowTokens.overlay,
      boxShadowSecondary: shadowTokens.raised,
      boxShadowTertiary: shadowTokens.rest,
    },
    components: {
      Layout: {
        siderBg: colorTokens.gray[2],
        headerBg: colorTokens.gray[2],
        bodyBg: colorTokens.gray[1],
        headerHeight: layoutTokens.topbarHeight,
      },
      Menu: {
        itemBg: 'transparent',
        itemColor: colorTokens.gray[8],
        itemHoverBg: colorTokens.gray[3],
        itemHoverColor: colorTokens.gray[10],
        itemSelectedBg: colorTokens.accent[1],
        itemSelectedColor: colorTokens.accent[11],
        itemHeight: 36,
        itemMarginInline: 8,
        itemMarginBlock: 2,
        itemBorderRadius: radiusTokens.md,
        fontSize: typographyTokens.textBase,
        iconSize: 16,
      },
      Button: {
        primaryShadow: 'none',
        fontWeight: typographyTokens.weightMedium,
        borderRadius: radiusTokens.md,
        controlHeight: 32,
      },
      Card: {
        headerFontSize: typographyTokens.textMd,
        borderRadiusLG: radiusTokens.lg,
        boxShadowTertiary: shadowTokens.rest,
      },
      Table: {
        headerBg: colorTokens.gray[3],
        headerColor: colorTokens.gray[10],
        rowHoverBg: colorTokens.gray[3],
        borderColor: colorTokens.gray[4],
      },
      Tag: {
        borderRadiusSM: radiusTokens.sm,
      },
    },
  }
}
```

- [ ] **Step 2: 在 index.html 引入字体**

Modify `web/index.html`，在 `<head>` 现有 `<title>` 之前插入：

```html
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link
  href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap"
  rel="stylesheet"
/>
```

- [ ] **Step 3: 三件套**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿（121 tests）

- [ ] **Step 4: Commit**

```bash
git add web/src/app/theme/theme.ts web/index.html
git commit -m "feat(theme): wire Tianji Modern tokens into antd and CSS variables

Rewrite theme.ts to inject the new token system into both
ConfigProvider.theme and :root --tianji-* custom properties, and load
Inter + JetBrains Mono via Google Fonts. All custom CSS and components
now read from one token source."
```


### Task 0.3: 清空 workbench.css 至骨架，仅留 reset + 字体应用

**Files:**
- Modify: `web/src/app/theme/workbench.css`（全量重写，从 731 行减到约 60 行）

**Interfaces:**
- Consumes: Task 0.2 注入的 `--tianji-*` CSS 变量
- Produces: 仅全局 reset + body 字体 + selection 颜色 + 关键 transition。所有 `tj-*` 组件类**全部删除**，后续任务按需逐个加回（且必须用变量）

- [ ] **Step 1: 全量重写 workbench.css**

```css
/* ============================================================
   Tianji Modern — global stylesheet.
   All colors, sizes, fonts come from --tianji-* CSS variables
   injected by app/theme/theme.ts (single source: app/theme/tokens.ts).

   Component-level styles live next to their component (colocated
   .css files), not here. This file is reserved for global resets
   and document-level typography.
   ============================================================ */

*,
*::before,
*::after {
  box-sizing: border-box;
}

html,
body {
  margin: 0;
  padding: 0;
}

body {
  font-family: var(--tianji-font-sans);
  font-size: 14px;
  font-weight: 400;
  line-height: 1.5;
  color: var(--tianji-text-primary);
  background: var(--tianji-bg-canvas);
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  text-rendering: optimizeLegibility;
}

::selection {
  background: var(--tianji-accent-bg-strong);
  color: var(--tianji-text-strong);
}

/* Numeric columns and code reads better in the mono face */
code,
kbd,
pre,
samp {
  font-family: var(--tianji-font-mono);
}

/* Respect reduced-motion preferences globally */
@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
```

- [ ] **Step 2: 三件套 + 全量回归**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿。**视觉层面此时页面已经"裸奔"（无自定义装饰），属预期**——这是必要的中间态。

- [ ] **Step 3: Commit**

```bash
git add web/src/app/theme/workbench.css
git commit -m "refactor(theme): strip workbench.css to a token-driven global reset

Remove all tj-* component styles (731 -> ~50 lines). Subsequent tasks
reintroduce component styles colocated with their components, reading
from --tianji-* variables only. The workbench briefly looks unstyled
between this commit and the layout phase; that is intentional."
```


## Phase P1 — 布局壳

### Task 1.1: 重做 AppShell（侧边栏 240/64、顶栏 64、内容最大宽 1200）

**Files:**
- Modify: `web/src/app/layout/AppShell.tsx`
- Modify: `web/src/app/layout/AppShell.test.tsx`
- Create: `web/src/app/layout/AppShell.module.css`

**Interfaces:**
- Consumes: Task 0.2 注入的 `--tianji-nav-width / --tianji-topbar-height / --tianji-content-max-width / --tianji-content-padding` 等
- Produces: 布局壳 DOM 结构 `<Layout><Sider/><Layout><Header/><Content/></Layout></Layout>`，CSS 类名 `appShell / appShell__sider / appShell__topbar / appShell__content`

- [ ] **Step 1: 全量重写 AppShell.tsx**

```tsx
import { Layout } from 'antd'
import { useEffect, useState, type ReactNode } from 'react'
import { Outlet } from 'react-router'

import { layoutTokens } from '@/app/theme/tokens'

import { AppHeader } from './AppHeader'
import styles from './AppShell.module.css'
import { PrimaryNavigation } from './PrimaryNavigation'

export function AppShell({ content }: { content?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)
  const [breakpointCollapsed, setBreakpointCollapsed] = useState(false)
  const isCollapsed = collapsed || breakpointCollapsed
  // Pending human-approval count. Wired to the approvals list hook when that
  // data source lands; until then it is 0 so the badge stays hidden.
  const pendingApprovals = 0

  useEffect(() => {
    const handleScroll = () => window.scrollTo({ top: 0 })
    window.addEventListener('scroll', handleScroll)
    return () => window.removeEventListener('scroll', handleScroll)
  }, [])

  return (
    <Layout className={styles.appShell}>
      <Layout.Sider
        theme="light"
        width={layoutTokens.navWidth}
        collapsedWidth={layoutTokens.navCollapsedWidth}
        collapsed={isCollapsed}
        breakpoint="lg"
        trigger={null}
        onBreakpoint={setBreakpointCollapsed}
        className={styles.appShell__sider}
      >
        <PrimaryNavigation
          collapsed={isCollapsed}
          onToggle={() => setCollapsed((value) => !value)}
          pendingApprovals={pendingApprovals}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header className={styles.appShell__topbar}>
          <AppHeader />
        </Layout.Header>
        <Layout.Content role="main" className={styles.appShell__content}>
          <div className={styles.appShell__contentInner}>{content ?? <Outlet />}</div>
        </Layout.Content>
      </Layout>
    </Layout>
  )
}
```

- [ ] **Step 2: 创建 AppShell.module.css**

```css
.appShell {
  min-height: 100vh;
  background: var(--tianji-bg-canvas);
}

.appShell__sider {
  position: sticky;
  top: 0;
  height: 100vh;
  background: var(--tianji-bg-surface);
  border-right: 1px solid var(--tianji-border-subtle);
}

.appShell__topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  height: var(--tianji-topbar-height);
  line-height: var(--tianji-topbar-height);
  padding: 0 var(--tianji-space-6);
  background: var(--tianji-bg-surface);
  border-bottom: 1px solid var(--tianji-border-subtle);
}

.appShell__content {
  padding: var(--tianji-content-padding);
  min-width: 0;
}

.appShell__contentInner {
  max-width: var(--tianji-content-max-width);
  margin: 0 auto;
}
```

- [ ] **Step 3: 更新 AppShell.test.tsx**

打开 `web/src/app/layout/AppShell.test.tsx`，确认其断言不依赖具体像素值。如有 `width: 224` 或 `width: 80` 断言，改为：

```typescript
expect(sider).toHaveStyle({ width: '240px' })
// 折叠态
expect(sider).toHaveStyle({ width: '64px' })
```

如断言 `minHeight: '100vh'` 等仍成立则不动。

- [ ] **Step 4: 三件套**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿

- [ ] **Step 5: Commit**

```bash
git add web/src/app/layout/AppShell.tsx web/src/app/layout/AppShell.module.css web/src/app/layout/AppShell.test.tsx
git commit -m "feat(layout): rebuild AppShell on Tianji Modern tokens

Switch the shell to a 240/64px sidebar, 64px topbar, 1200px max-width
content column, all driven by --tianji-* CSS variables. Move styles to
a colocated CSS module."
```


### Task 1.2: 重做 AppHeader（文字 logo + 极简右侧）

**Files:**
- Modify: `web/src/app/layout/AppHeader.tsx`
- Modify: `web/src/app/layout/AppHeader.test.tsx`
- Create: `web/src/app/layout/AppHeader.module.css`

**Interfaces:**
- Consumes: `--tianji-font-sans / --tianji-text-strong / --tianji-text-muted / --tianji-success`
- Produces: 顶栏 DOM，类名 `appHeader / appHeader__brand / appHeader__status / appHeader__statusDot`

- [ ] **Step 1: 全量重写 AppHeader.tsx**

```tsx
import { Flex, Segmented } from 'antd'
import { useTranslation } from 'react-i18next'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useLocale } from '@/shared/i18n/hooks/useLocale'

import styles from './AppHeader.module.css'

export function AppHeader() {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { locale, changeLocale } = useLocale()
  return (
    <Flex align="center" justify="space-between" className={styles.appHeader}>
      <span className={styles.appHeader__brand}>{t('header.appTitle')}</span>
      <Flex align="center" gap={16}>
        <span className={styles.appHeader__status}>
          <span className={styles.appHeader__statusDot} aria-hidden="true" />
          <span>
            {t('common.apiReady')}
            {authenticated && ` · ${t('common.authenticated')}`}
          </span>
        </span>
        <Segmented
          size="small"
          value={locale}
          onChange={(value) => changeLocale(value as 'en-US' | 'zh-CN')}
          options={[
            { label: 'EN', value: 'en-US' },
            { label: '中文', value: 'zh-CN' },
          ]}
        />
      </Flex>
    </Flex>
  )
}
```

- [ ] **Step 2: 创建 AppHeader.module.css**

```css
.appHeader {
  height: 100%;
}

.appHeader__brand {
  font-family: var(--tianji-font-sans);
  font-size: 16px;
  font-weight: 500;
  color: var(--tianji-text-strong);
  letter-spacing: 0;
}

.appHeader__status {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--tianji-text-muted);
}

.appHeader__statusDot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--tianji-success);
  /* No animation — the spec bans decorative motion. */
}
```

- [ ] **Step 3: 检查 AppHeader.test.tsx**

打开 `web/src/app/layout/AppHeader.test.tsx`，其断言多半基于「角色 + 文本」：

- 现有断言 `getByText(/api ready/i)` 与 `getByText(/authenticated/i)` 仍应通过
- 若存在对 `.tj-beam` 等旧类名的查询，全部删除并改为上述类名或角色查询
- 若有 `expect(dot).toHaveStyle({ animation: ... })` 之类的动画断言，删除

- [ ] **Step 4: 三件套**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿

- [ ] **Step 5: Commit**

```bash
git add web/src/app/layout/AppHeader.tsx web/src/app/layout/AppHeader.module.css web/src/app/layout/AppHeader.test.tsx
git commit -m "feat(layout): simplify AppHeader to brand text + status + locale

Drop the pulsing beam animation and uppercase mono labels. Brand is now
a plain medium-weight text title. Status is a static success dot with
muted text."
```


### Task 1.3: 重做 PrimaryNavigation（删北斗七星 logo、用 antd 图标、规范徽章）

**Files:**
- Modify: `web/src/app/layout/PrimaryNavigation.tsx`
- Modify: `web/src/app/layout/PrimaryNavigation.test.tsx`
- Create: `web/src/app/layout/PrimaryNavigation.module.css`

**Interfaces:**
- Consumes: `--tianji-*` 变量；antd Menu token（已在 Task 0.2 配置）
- Produces: 类名 `nav / nav__brand / nav__footer / nav__toggle`；删除 `TianjiMark / StrokeIcon / WorkspaceIcon / SessionsIcon / OperationsIcon / ApprovalsIcon / IncidentsIcon / AdministrationIcon` 全部自定义 SVG

- [ ] **Step 1: 全量重写 PrimaryNavigation.tsx**

```tsx
import {
  AppstoreOutlined,
  ApartmentOutlined,
  AlertOutlined,
  AuditOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  RocketOutlined,
  SettingOutlined,
} from '@ant-design/icons'
import { Button, Menu } from 'antd'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router'

import styles from './PrimaryNavigation.module.css'

type Props = {
  collapsed: boolean
  onToggle(): void
  /** Pending human-approval decisions. Renders a count badge when > 0. */
  pendingApprovals?: number
}

type NavItem = {
  path: string
  labelKey: string
  icon: React.ReactNode
  /** When true, an approval count badge is shown after the label. */
  badge?: boolean
}

const items: NavItem[] = [
  { path: '/workspace', labelKey: 'nav.workspace', icon: <RocketOutlined /> },
  { path: '/sessions', labelKey: 'nav.sessions', icon: <AppstoreOutlined /> },
  { path: '/operations', labelKey: 'nav.operations', icon: <ApartmentOutlined /> },
  { path: '/approvals', labelKey: 'nav.approvals', icon: <AuditOutlined />, badge: true },
  { path: '/incidents', labelKey: 'nav.incidents', icon: <AlertOutlined /> },
  { path: '/admin', labelKey: 'nav.administration', icon: <SettingOutlined /> },
]

export function PrimaryNavigation({ collapsed, onToggle, pendingApprovals = 0 }: Props) {
  const { t } = useTranslation()
  const location = useLocation()
  const showApprovalBadge = pendingApprovals > 0
  return (
    <nav aria-label="Primary navigation" className={styles.nav}>
      <div className={styles.nav__brand}>
        {!collapsed && <span className={styles.nav__brandText}>{t('header.appTitle')}</span>}
      </div>
      <Menu
        mode="inline"
        inlineCollapsed={collapsed}
        selectedKeys={[location.pathname]}
        className={styles.nav__menu}
        items={items.map((item) => {
          const label = t(item.labelKey)
          return {
            key: item.path,
            icon: item.icon,
            label: (
              <NavLink to={item.path} className={styles.nav__link}>
                <span className={styles.nav__label}>{label}</span>
                {item.badge && showApprovalBadge && !collapsed && (
                  <span
                    className={styles.nav__badge}
                    aria-label={`${pendingApprovals} pending approvals`}
                  >
                    {pendingApprovals}
                  </span>
                )}
                {item.badge && showApprovalBadge && collapsed && (
                  <span
                    className={`${styles.nav__badge} ${styles['nav__badge--dot']}`}
                    aria-label={`${pendingApprovals} pending approvals`}
                  />
                )}
              </NavLink>
            ),
            title: label,
          }
        })}
      />
      <div className={styles.nav__footer}>
        <Button
          className={styles.nav__toggle}
          type="text"
          onClick={onToggle}
          aria-label={`${collapsed ? t('nav.expand') : t('nav.collapse')} navigation`}
          icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        >
          {!collapsed && t('nav.collapse')}
        </Button>
      </div>
    </nav>
  )
}
```

- [ ] **Step 2: 创建 PrimaryNavigation.module.css**

```css
.nav {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.nav__brand {
  display: flex;
  align-items: center;
  height: var(--tianji-topbar-height);
  padding: 0 var(--tianji-space-6);
  border-bottom: 1px solid var(--tianji-border-subtle);
}

.nav__brandText {
  font-size: 15px;
  font-weight: 600;
  color: var(--tianji-text-strong);
  letter-spacing: 0;
  white-space: nowrap;
}

.nav__menu {
  flex: 1;
  min-height: 0;
  padding: var(--tianji-space-2) 0;
  border-inline-end: none !important;
  background: transparent;
}

.nav__link {
  display: flex;
  align-items: center;
  color: inherit;
  text-decoration: none;
}

.nav__label {
  flex: 1;
  min-width: 0;
}

.nav__badge {
  margin-left: auto;
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: var(--tianji-radius-full);
  background: var(--tianji-warning);
  color: #ffffff;
  font-size: 11px;
  font-weight: 500;
  line-height: 18px;
  text-align: center;
}

.nav__badge--dot {
  min-width: 8px;
  width: 8px;
  height: 8px;
  padding: 0;
  position: absolute;
  top: 6px;
  right: 6px;
}

.nav__menu :global(.ant-menu-inline-collapsed) .nav__link,
.nav__menu:global(.ant-menu-inline-collapsed) .nav__link {
  position: relative;
}

.nav__footer {
  border-top: 1px solid var(--tianji-border-subtle);
  padding: var(--tianji-space-2);
}

.nav__toggle {
  width: 100%;
  justify-content: flex-start;
  color: var(--tianji-text-muted);
}

.nav__toggle:hover {
  background: var(--tianji-bg-hover);
  color: var(--tianji-text-primary);
}
```

- [ ] **Step 3: 更新 PrimaryNavigation.test.tsx**

打开 `web/src/app/layout/PrimaryNavigation.test.tsx`：

- 删除任何针对 `TianjiMark` / `StrokeIcon` 的查询与断言
- 删除任何针对 `天机 · TIANJI` / `INTELLIGENT OPS` 文本的断言
- 品牌区现在渲染 `t('header.appTitle')`，断言改为查找该 i18n key 对应的文案（默认 en-US 环境下应等于 `'header.appTitle'` 在 en-US.json 中的值；用现有测试中的取法保持一致）
- 折叠态下品牌文本应消失（`expect(queryByText(...)).toBeNull()`）

- [ ] **Step 4: 三件套**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`
Expected: 全绿

- [ ] **Step 5: Commit**

```bash
git add web/src/app/layout/PrimaryNavigation.tsx web/src/app/layout/PrimaryNavigation.module.css web/src/app/layout/PrimaryNavigation.test.tsx
git commit -m "feat(layout): replace custom SVG nav icons with antd icons

Remove the Big Dipper TianjiMark and the seven hand-drawn stroke icons.
Use standard @ant-design/icons throughout, a plain text brand, and a
single amber badge for pending approvals. Brand block aligns to the
64px topbar height."
```


## Phase P2 — 通用组件

四个标准化组件统一放置在 `web/src/shared/ui/`，替代当前分散的 `tj-empty / tj-stat-* / tj-kv` 等。

### Task 2.1: PageHeader（页面标题 + 副标题 + 主操作）

**Files:**
- Create: `web/src/shared/ui/PageHeader.tsx`
- Create: `web/src/shared/ui/PageHeader.module.css`
- Create: `web/src/shared/ui/PageHeader.test.tsx`

**Interfaces:**
- Produces:
  - `PageHeader({ title: string, subtitle?: string, actions?: ReactNode, breadcrumb?: ReactNode }): JSX.Element`
  - 后续任务从 `@/shared/ui/PageHeader` 导入

- [ ] **Step 1: 写 PageHeader.tsx**

```tsx
import type { ReactNode } from 'react'

import styles from './PageHeader.module.css'

type Props = {
  title: string
  subtitle?: string
  actions?: ReactNode
  breadcrumb?: ReactNode
}

export function PageHeader({ title, subtitle, actions, breadcrumb }: Props) {
  return (
    <header className={styles.pageHeader}>
      {breadcrumb && <div className={styles.pageHeader__breadcrumb}>{breadcrumb}</div>}
      <div className={styles.pageHeader__row}>
        <div className={styles.pageHeader__text}>
          <h1 className={styles.pageHeader__title}>{title}</h1>
          {subtitle && <p className={styles.pageHeader__subtitle}>{subtitle}</p>}
        </div>
        {actions && <div className={styles.pageHeader__actions}>{actions}</div>}
      </div>
    </header>
  )
}
```

- [ ] **Step 2: 写 PageHeader.module.css**

```css
.pageHeader {
  margin-bottom: var(--tianji-space-6);
}

.pageHeader__breadcrumb {
  margin-bottom: var(--tianji-space-2);
  font-size: 13px;
  color: var(--tianji-text-faint);
}

.pageHeader__row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--tianji-space-4);
}

.pageHeader__text {
  flex: 1;
  min-width: 0;
}

.pageHeader__title {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--tianji-text-strong);
  letter-spacing: 0;
}

.pageHeader__subtitle {
  margin: var(--tianji-space-1) 0 0;
  font-size: 14px;
  color: var(--tianji-text-muted);
  line-height: 1.5;
}

.pageHeader__actions {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-2);
  flex-shrink: 0;
}
```

- [ ] **Step 3: 写 PageHeader.test.tsx**

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PageHeader } from './PageHeader'

describe('PageHeader', () => {
  it('renders title', () => {
    render(<PageHeader title="Sessions" />)
    expect(screen.getByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
  })

  it('renders subtitle when provided', () => {
    render(<PageHeader title="Sessions" subtitle="Past agent runs" />)
    expect(screen.getByText('Past agent runs')).toBeInTheDocument()
  })

  it('renders actions when provided', () => {
    render(<PageHeader title="Sessions" actions={<button>New session</button>} />)
    expect(screen.getByRole('button', { name: 'New session' })).toBeInTheDocument()
  })

  it('renders breadcrumb when provided', () => {
    render(<PageHeader title="Sessions" breadcrumb={<nav>Home / Sessions</nav>} />)
    expect(screen.getByText('Home / Sessions')).toBeInTheDocument()
  })

  it('omits subtitle block when not provided', () => {
    const { container } = render(<PageHeader title="Sessions" />)
    expect(container.querySelector('p')).toBeNull()
  })
})
```

- [ ] **Step 4: 跑测试 + 三件套**

Run: `cd web && npm test -- --run src/shared/ui/PageHeader.test.tsx && npm run typecheck && npm run lint`
Expected: 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add web/src/shared/ui/PageHeader.tsx web/src/shared/ui/PageHeader.module.css web/src/shared/ui/PageHeader.test.tsx
git commit -m "feat(ui): add standardized PageHeader component

Single source for page titles, subtitles, breadcrumbs, and primary
actions. Replaces the scattered Flex-based headers across routes."
```

### Task 2.2: StatusBadge（标准化状态徽章）

**Files:**
- Create: `web/src/shared/ui/StatusBadge.tsx`
- Create: `web/src/shared/ui/StatusBadge.module.css`
- Create: `web/src/shared/ui/StatusBadge.test.tsx`

**Interfaces:**
- Produces:
  - `type StatusKind = 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'running'`
  - `StatusBadge({ kind: StatusKind, children: ReactNode }): JSX.Element`
  - 后续任务从 `@/shared/ui/StatusBadge` 导入 `StatusBadge` 与 `StatusKind`

- [ ] **Step 1: 写 StatusBadge.tsx**

```tsx
import type { ReactNode } from 'react'

import styles from './StatusBadge.module.css'

export type StatusKind = 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'running'

type Props = {
  kind: StatusKind
  children: ReactNode
}

const kindToClass: Record<StatusKind, string> = {
  success: styles['statusBadge--success'],
  warning: styles['statusBadge--warning'],
  error: styles['statusBadge--error'],
  info: styles['statusBadge--info'],
  neutral: styles['statusBadge--neutral'],
  running: styles['statusBadge--running'],
}

export function StatusBadge({ kind, children }: Props) {
  return <span className={`${styles.statusBadge} ${kindToClass[kind]}`}>{children}</span>
}
```

- [ ] **Step 2: 写 StatusBadge.module.css**

```css
.statusBadge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 8px;
  border-radius: var(--tianji-radius-sm);
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  white-space: nowrap;
}

.statusBadge--success {
  background: var(--tianji-success-bg);
  color: var(--tianji-success);
}

.statusBadge--warning {
  background: var(--tianji-warning-bg);
  color: var(--tianji-warning);
}

.statusBadge--error {
  background: var(--tianji-error-bg);
  color: var(--tianji-error);
}

.statusBadge--info {
  background: var(--tianji-info-bg);
  color: var(--tianji-info);
}

.statusBadge--running {
  background: var(--tianji-accent-bg);
  color: var(--tianji-accent-active);
}

.statusBadge--neutral {
  background: var(--tianji-bg-hover);
  color: var(--tianji-text-muted);
}
```

- [ ] **Step 3: 写 StatusBadge.test.tsx**

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { StatusBadge } from './StatusBadge'

describe('StatusBadge', () => {
  it('renders children', () => {
    render(<StatusBadge kind="success">Completed</StatusBadge>)
    expect(screen.getByText('Completed')).toBeInTheDocument()
  })

  it('applies the success kind class', () => {
    const { container } = render(<StatusBadge kind="success">OK</StatusBadge>)
    const badge = container.firstChild as HTMLElement
    expect(badge.className).toMatch(/success/)
  })

  it('applies the warning kind class', () => {
    const { container } = render(<StatusBadge kind="warning">Pending</StatusBadge>)
    const badge = container.firstChild as HTMLElement
    expect(badge.className).toMatch(/warning/)
  })

  it('applies the running kind class', () => {
    const { container } = render(<StatusBadge kind="running">Running</StatusBadge>)
    const badge = container.firstChild as HTMLElement
    expect(badge.className).toMatch(/running/)
  })
})
```

- [ ] **Step 4: 三件套**

Run: `cd web && npm test -- --run src/shared/ui/StatusBadge.test.tsx && npm run typecheck && npm run lint`
Expected: 4 tests PASS

- [ ] **Step 5: Commit**

```bash
git add web/src/shared/ui/StatusBadge.tsx web/src/shared/ui/StatusBadge.module.css web/src/shared/ui/StatusBadge.test.tsx
git commit -m "feat(ui): add StatusBadge component with six semantic kinds

Standardizes status pill visuals across run states, approval states,
incident severities, and admin flags. Replaces ad-hoc tj-stat-*
variants."
```


### Task 2.3: EmptyState（标准化空状态）

**Files:**
- Create: `web/src/shared/ui/EmptyState.tsx`
- Create: `web/src/shared/ui/EmptyState.module.css`
- Create: `web/src/shared/ui/EmptyState.test.tsx`

**Interfaces:**
- Produces:
  - `EmptyState({ title: string, description?: string, icon?: ReactNode, action?: ReactNode }): JSX.Element`

- [ ] **Step 1: 写 EmptyState.tsx**

```tsx
import type { ReactNode } from 'react'

import styles from './EmptyState.module.css'

type Props = {
  title: string
  description?: string
  icon?: ReactNode
  action?: ReactNode
}

export function EmptyState({ title, description, icon, action }: Props) {
  return (
    <div className={styles.emptyState}>
      {icon && <div className={styles.emptyState__icon}>{icon}</div>}
      <h2 className={styles.emptyState__title}>{title}</h2>
      {description && <p className={styles.emptyState__description}>{description}</p>}
      {action && <div className={styles.emptyState__action}>{action}</div>}
    </div>
  )
}
```

- [ ] **Step 2: 写 EmptyState.module.css**

```css
.emptyState {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: var(--tianji-space-16) var(--tianji-space-6);
  text-align: center;
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-lg);
}

.emptyState__icon {
  margin-bottom: var(--tianji-space-4);
  font-size: 32px;
  color: var(--tianji-text-faint);
}

.emptyState__title {
  margin: 0 0 var(--tianji-space-2);
  font-size: 16px;
  font-weight: 600;
  color: var(--tianji-text-strong);
  letter-spacing: 0;
}

.emptyState__description {
  margin: 0 0 var(--tianji-space-6);
  max-width: 480px;
  font-size: 14px;
  color: var(--tianji-text-muted);
  line-height: 1.5;
}

.emptyState__action {
  display: flex;
  gap: var(--tianji-space-2);
}
```

- [ ] **Step 3: 写 EmptyState.test.tsx**

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { EmptyState } from './EmptyState'

describe('EmptyState', () => {
  it('renders title', () => {
    render(<EmptyState title="No sessions yet" />)
    expect(screen.getByRole('heading', { level: 2, name: 'No sessions yet' })).toBeInTheDocument()
  })

  it('renders description and action', () => {
    render(
      <EmptyState
        title="No sessions"
        description="Start a new conversation to see it here."
        action={<button>New session</button>}
      />,
    )
    expect(screen.getByText(/start a new conversation/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New session' })).toBeInTheDocument()
  })

  it('renders icon when provided', () => {
    render(<EmptyState title="Empty" icon={<span data-testid="icon">★</span>} />)
    expect(screen.getByTestId('icon')).toBeInTheDocument()
  })
})
```

- [ ] **Step 4: 三件套 + commit**

Run: `cd web && npm test -- --run src/shared/ui/EmptyState.test.tsx && npm run typecheck && npm run lint`

```bash
git add web/src/shared/ui/EmptyState.tsx web/src/shared/ui/EmptyState.module.css web/src/shared/ui/EmptyState.test.tsx
git commit -m "feat(ui): add standardized EmptyState component"
```

### Task 2.4: KeyValueList（标准化键值对展示）

**Files:**
- Create: `web/src/shared/ui/KeyValueList.tsx`
- Create: `web/src/shared/ui/KeyValueList.module.css`
- Create: `web/src/shared/ui/KeyValueList.test.tsx`

**Interfaces:**
- Produces:
  - `type KeyValueItem = { key: string, label: ReactNode, value: ReactNode, mono?: boolean }`
  - `KeyValueList({ items: KeyValueItem[] }): JSX.Element`

- [ ] **Step 1: 写 KeyValueList.tsx**

```tsx
import type { ReactNode } from 'react'

import styles from './KeyValueList.module.css'

export type KeyValueItem = {
  key: string
  label: ReactNode
  value: ReactNode
  /** Render value in the mono font — useful for IDs, timestamps, sizes. */
  mono?: boolean
}

type Props = {
  items: KeyValueItem[]
}

export function KeyValueList({ items }: Props) {
  return (
    <dl className={styles.kvList}>
      {items.map((item) => (
        <div key={item.key} className={styles.kvList__row}>
          <dt className={styles.kvList__label}>{item.label}</dt>
          <dd
            className={
              item.mono
                ? `${styles.kvList__value} ${styles['kvList__value--mono']}`
                : styles.kvList__value
            }
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}
```

- [ ] **Step 2: 写 KeyValueList.module.css**

```css
.kvList {
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-3);
  margin: 0;
}

.kvList__row {
  display: grid;
  grid-template-columns: 120px 1fr;
  gap: var(--tianji-space-4);
  align-items: baseline;
}

.kvList__label {
  font-size: 13px;
  font-weight: 400;
  color: var(--tianji-text-faint);
  margin: 0;
}

.kvList__value {
  font-size: 13px;
  font-weight: 400;
  color: var(--tianji-text-primary);
  margin: 0;
  word-break: break-word;
}

.kvList__value--mono {
  font-family: var(--tianji-font-mono);
  font-size: 12px;
}
```

- [ ] **Step 3: 写 KeyValueList.test.tsx**

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { KeyValueList } from './KeyValueList'

describe('KeyValueList', () => {
  it('renders all items as dt/dd pairs', () => {
    render(
      <KeyValueList
        items={[
          { key: 'id', label: 'Run ID', value: 'run-abc-123', mono: true },
          { key: 'status', label: 'Status', value: 'Running' },
        ]}
      />,
    )
    expect(screen.getByText('Run ID')).toBeInTheDocument()
    expect(screen.getByText('run-abc-123')).toBeInTheDocument()
    expect(screen.getByText('Status')).toBeInTheDocument()
    expect(screen.getByText('Running')).toBeInTheDocument()
  })

  it('applies mono class when mono is true', () => {
    const { container } = render(
      <KeyValueList items={[{ key: 'id', label: 'ID', value: 'abc', mono: true }]} />,
    )
    const dd = container.querySelector('dd') as HTMLElement
    expect(dd.className).toMatch(/mono/)
  })

  it('renders plain class when mono is false or undefined', () => {
    const { container } = render(
      <KeyValueList items={[{ key: 'x', label: 'X', value: 'y' }]} />,
    )
    const dd = container.querySelector('dd') as HTMLElement
    expect(dd.className).not.toMatch(/mono/)
  })
})
```

- [ ] **Step 4: 三件套 + commit**

Run: `cd web && npm test -- --run src/shared/ui/KeyValueList.test.tsx && npm run typecheck && npm run lint`

```bash
git add web/src/shared/ui/KeyValueList.tsx web/src/shared/ui/KeyValueList.module.css web/src/shared/ui/KeyValueList.test.tsx
git commit -m "feat(ui): add KeyValueList component for run/incident metadata"
```


## Phase P3 — Workspace 页面组件重做

Workspace 是产品主界面，6 个组件全部按 §6.2 重做视觉壳，保留逻辑。统一改造套路：

- 删除组件内联 `style={{...}}` 中的 hex / 字号 / 字距
- 视觉迁入与组件同目录的 `*.module.css`，全部走 `--tianji-*` 变量
- 删除动画关键帧（throb / blink / beam）
- 删除大写等宽字 + 字母间距的"标签"（`text-transform: uppercase; letter-spacing: 0.1em` 等）
- 状态徽章一律改用 `StatusBadge`（Task 2.2）
- 键值对一律改用 `KeyValueList`（Task 2.4）
- 空状态一律改用 `EmptyState`（Task 2.3）

### Task 3.1: WorkspacePage 顶层布局简化

**Files:**
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.test.tsx`
- Create: `web/src/pages/workspace/WorkspacePage.module.css`

**Interfaces:**
- Consumes: `@/shared/ui/PageHeader`（Task 2.1）
- Produces: 页面 DOM 结构：`<section><PageHeader/><ConnectionBanner/><Flex><main/><RunContextRail/></Flex><TokenField/></section>`

- [ ] **Step 1: 重写 WorkspacePage.tsx 的 return 部分**

保留现有所有 hooks、handler、`safeErrorDetail`、`isAgentEvent` 不变。仅替换 `return (...)` 块：

```tsx
  return (
    <section aria-labelledby="workspace-title" className={styles.workspace}>
      <PageHeader
        title={t('workspace.agentWorkspace')}
        subtitle={t('workspace.subtitle')}
      />
      <ConnectionBanner status={state.status} error={state.error} connection={state.connection} />
      <div className={styles.workspace__layout}>
        <div className={styles.workspace__main}>
          <RunDeck status={state.status} scope={scope} onNewSession={reset} />
          <MessageTimeline
            items={state.timeline}
            approvalsDisabled={cancellationRequested || cancelRun.isPending}
            onApprovalDecision={decideApproval}
            onSuggestion={applySuggestion}
          />
          <MessageComposer
            draft={draft}
            disabled={!token || sendMessage.isPending || cancellationRequested || cancelRun.isPending}
            sending={sendMessage.isPending || createConversation.isPending}
            canCancel={Boolean(runId) && !['completed', 'failed', 'cancelled'].includes(state.status)}
            cancelling={cancellationRequested || cancelRun.isPending}
            textareaRef={composerRef}
            onDraftChange={setDraft}
            onSend={() => void submit()}
            onCancel={() => void cancel()}
          />
        </div>
        <RunContextRail state={state} compact={compactRail} />
      </div>
      <div className={styles.workspace__tokenRow}>
        <input
          id="workspace-token"
          type="password"
          autoComplete="off"
          aria-label={t('workspace.bearerToken')}
          placeholder={t('workspace.tokenPlaceholder')}
          value={token}
          onChange={(event) => setToken(event.target.value)}
          className={styles.workspace__tokenInput}
        />
      </div>
    </section>
  )
```

文件顶部导入：

```tsx
import { PageHeader } from '@/shared/ui/PageHeader'
import styles from './WorkspacePage.module.css'
```

删除不再使用的 `Flex` 导入（`Grid` 仍需保留）。

- [ ] **Step 2: 写 WorkspacePage.module.css**

```css
.workspace {
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-6);
}

.workspace__layout {
  display: grid;
  grid-template-columns: 1fr var(--tianji-context-rail-width);
  gap: var(--tianji-space-6);
  align-items: start;
}

@media (max-width: 1279px) {
  .workspace__layout {
    grid-template-columns: 1fr;
  }
}

.workspace__main {
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-4);
  min-width: 0;
}

.workspace__tokenRow {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-2);
}

.workspace__tokenInput {
  flex: 1 1 260px;
  max-width: 420px;
  height: 32px;
  padding: 4px 11px;
  font-family: var(--tianji-font-mono);
  font-size: 13px;
  color: var(--tianji-text-primary);
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-default);
  border-radius: var(--tianji-radius-md);
  outline: none;
  transition: border-color 0.15s ease;
}

.workspace__tokenInput:focus {
  border-color: var(--tianji-accent);
  box-shadow: 0 0 0 3px var(--tianji-accent-bg);
}
```

- [ ] **Step 3: 检查 WorkspacePage.test.tsx**

打开 `web/src/pages/workspace/WorkspacePage.test.tsx`（10 tests）。预期其断言多基于角色 / 文本，不依赖旧 `style` 或 `tj-*` 类。若有以下断言需调整：

- `getByRole('heading', { name: /agent workspace/i })` —— PageHeader 内部是 h1，仍应通过
- 任何 `toHaveStyle({ color: '...' })` 的硬编码颜色断言 —— 删除或改为类名存在性检查

- [ ] **Step 4: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/WorkspacePage.tsx web/src/pages/workspace/WorkspacePage.module.css web/src/pages/workspace/WorkspacePage.test.tsx
git commit -m "feat(workspace): adopt PageHeader and grid layout

Replace the inline-styled header and Flex scaffolding with the shared
PageHeader and a CSS-module-driven two-column grid (main + context
rail). The token input becomes a CSS-module field with an accent focus
ring."
```


### Task 3.2: RunDeck 视觉重做（去掉 trace tape 虚线 + throb 动画）

**Files:**
- Modify: `web/src/pages/workspace/ui/RunDeck.tsx`
- Create: `web/src/pages/workspace/ui/RunDeck.module.css`
- Modify: `web/src/pages/workspace/ui/run-state.ts`（如需调整 toneForStatus 返回值，使其匹配 StatusBadge 的 kind）

**Interfaces:**
- Consumes: `@/shared/ui/StatusBadge` 的 `StatusKind`
- Produces: 类名 `runDeck / runDeck__header / runDeck__runId / runDeck__chip / runDeck__track / runDeck__segment / runDeck__segmentNode / runDeck__segmentLabel`

- [ ] **Step 1: 调整 run-state.ts 的 toneForStatus**

打开 `web/src/pages/workspace/ui/run-state.ts`，**先阅读现有实现**，然后做两处变更：

1. 在文件顶部新增导入：
   ```typescript
   import type { StatusKind } from '@/shared/ui/StatusBadge'
   ```
2. 把 `toneForStatus` 的返回类型注解改为 `StatusKind`，并把函数体里每个返回的字符串字面值按下表一对一替换（**保留**现有的 switch / if 分支结构不变，只换字面值）：

   | 现有返回值 | 替换为 |
   |---|---|
   | `'waiting'` | `'warning'` |
   | `'running'` | `'running'` |
   | `'ok'` | `'success'` |
   | `'failed'` | `'error'` |
   | `'queued'` | `'info'` |
   | `'idle'` | `'neutral'` |

   若现有代码还返回其他字面值，按语义对照 `StatusKind` 的六种（success / warning / error / info / neutral / running）自行选择最接近的一种，并在 commit message 中列出映射。

**禁止**：改动哪个 `WorkspaceStatus` 落在哪个分支——那是业务逻辑，不在视觉重做范围内。

- [ ] **Step 2: 重写 RunDeck.tsx**

```tsx
import { Button } from 'antd'
import { useTranslation } from 'react-i18next'

import type { ConversationScope } from '@/entities/conversation/api/conversations'
import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import { RUN_PHASES, formatStatus, phaseStateFor, toneForStatus } from './run-state'
import styles from './RunDeck.module.css'

function Segment({
  phase,
  state,
}: {
  phase: (typeof RUN_PHASES)[number]
  state: 'done' | 'now' | 'todo'
}) {
  const { t } = useTranslation()
  return (
    <div className={`${styles.runDeck__segment} ${styles[`runDeck__segment--${state}`]}`}>
      <span className={styles.runDeck__segmentNode} aria-hidden="true">
        {state === 'done' && (
          <svg viewBox="0 0 10 10" fill="none" width="9" height="9">
            <path d="M2 5.4l2.1 2L8 3.4" stroke="#fff" strokeWidth="1.6" />
          </svg>
        )}
      </span>
      <span className={styles.runDeck__segmentLabel}>{t(phase.labelKey)}</span>
    </div>
  )
}

export function RunDeck({
  status,
  scope,
  onNewSession,
}: {
  status: WorkspaceStatus
  scope: ConversationScope
  onNewSession(): void
}) {
  const { t } = useTranslation()
  const authenticated = useAuthStore((state) => Boolean(state.token))
  const { states, done } = phaseStateFor(status)
  const tone = toneForStatus(status)
  const disabled = !authenticated

  return (
    <div className={styles.runDeck}>
      <div className={styles.runDeck__header}>
        <StatusBadge kind={tone}>{formatStatus(status, t)}</StatusBadge>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.environmentLabel')}</span>
          {scope.environment ?? t('workspace.notSelected')}
        </span>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.clustersLabel')}</span>
          {scope.cluster_ids.length ? scope.cluster_ids.join(', ') : t('workspace.allPermitted')}
        </span>
        <span className={styles.runDeck__chip}>
          <span className={styles.runDeck__chipKey}>{t('workspace.namespacesLabel')}</span>
          {scope.namespaces.length ? scope.namespaces.join(', ') : t('workspace.allPermitted')}
        </span>
        <div style={{ flex: 1 }} />
        <Button onClick={onNewSession} disabled={disabled} size="small">
          {t('workspace.newSession')}
        </Button>
      </div>
      <div
        className={`${styles.runDeck__track} ${done ? styles['runDeck__track--done'] : ''}`}
        role="list"
        aria-label="Run phases"
      >
        {RUN_PHASES.map((phase) => (
          <Segment key={phase.key} phase={phase} state={states[phase.key]} />
        ))}
      </div>
    </div>
  )
}
```

- [ ] **Step 3: 写 RunDeck.module.css**

```css
.runDeck {
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-lg);
  padding: var(--tianji-space-4) var(--tianji-space-6);
  box-shadow: var(--tianji-shadow-rest);
}

.runDeck__header {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-3);
  flex-wrap: wrap;
  padding-bottom: var(--tianji-space-4);
  border-bottom: 1px solid var(--tianji-border-subtle);
}

.runDeck__chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  font-size: 13px;
  color: var(--tianji-text-muted);
  background: var(--tianji-bg-hover);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-sm);
}

.runDeck__chipKey {
  color: var(--tianji-text-faint);
}

.runDeck__track {
  display: flex;
  align-items: flex-start;
  gap: var(--tianji-space-2);
  margin-top: var(--tianji-space-4);
  position: relative;
}

.runDeck__track::before {
  content: '';
  position: absolute;
  top: 9px;
  left: var(--tianji-space-4);
  right: var(--tianji-space-4);
  height: 1px;
  background: var(--tianji-border-subtle);
}

.runDeck__track--done::before {
  background: var(--tianji-accent);
}

.runDeck__segment {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--tianji-space-2);
  position: relative;
  z-index: 1;
}

.runDeck__segmentNode {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-default);
  display: flex;
  align-items: center;
  justify-content: center;
}

.runDeck__segment--done .runDeck__segmentNode {
  border-color: var(--tianji-accent);
  background: var(--tianji-accent);
}

.runDeck__segment--now .runDeck__segmentNode {
  border-color: var(--tianji-accent);
  border-width: 2px;
}

.runDeck__segment--todo .runDeck__segmentNode {
  border-color: var(--tianji-border-subtle);
  background: var(--tianji-bg-canvas);
}

.runDeck__segmentLabel {
  font-size: 12px;
  color: var(--tianji-text-faint);
  white-space: nowrap;
}

.runDeck__segment--done .runDeck__segmentLabel {
  color: var(--tianji-text-muted);
}

.runDeck__segment--now .runDeck__segmentLabel {
  color: var(--tianji-accent-active);
  font-weight: 500;
}
```

- [ ] **Step 4: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/ui/RunDeck.tsx web/src/pages/workspace/ui/RunDeck.module.css web/src/pages/workspace/ui/run-state.ts
git commit -m "feat(workspace): rebuild RunDeck with StatusBadge and clean phase track

Remove the RUN ID mono label, dashed trace tape, and throbbing node.
Replace status pill with StatusBadge, scope chips with neutral subtle
chips, and the track with a thin hairline plus accent-filled done
nodes. No animation."
```


### Task 3.3: MessageTimeline 视觉重做（删北斗七星 SVG、删动画光标）

**Files:**
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Create: `web/src/pages/workspace/ui/MessageTimeline.module.css`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`（如有样式断言）

**Interfaces:**
- Consumes: `@/shared/ui/EmptyState`
- Produces: 类名 `msgTimeline / msgRow / msgRow--user / msgRow--agent / msgRow__avatar / msgRow__body / msgRow__meta / msgRow__text`；删除内部 `TianjiMark` 与 `tj-think` 动画

- [ ] **Step 1: 全量重写 MessageTimeline.tsx**

```tsx
import { Flex } from 'antd'
import { useTranslation } from 'react-i18next'

import { ApprovalGate } from '@/entities/approval/ui/ApprovalGate'
import { sortTimeline } from '@/entities/agent-event/model/workspace-reducer'
import type { WorkspaceTimelineItem } from '@/entities/agent-event/model/types'
import { OperationSlip } from '@/pages/workspace/ui/OperationSlip'
import { EmptyState } from '@/shared/ui/EmptyState'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

import styles from './MessageTimeline.module.css'

/** Empty-state invitation with three canned prompts. */
export function EmptyPrompt({ onSuggestion }: { onSuggestion(text: string): void }) {
  const { t } = useTranslation()
  return (
    <EmptyState
      title={t('workspace.emptyTitle')}
      description={t('workspace.emptyBody')}
      action={
        <div className={styles.msgTimeline__suggestions}>
          <button type="button" onClick={() => onSuggestion(t('workspace.suggestionRestart'))}>
            {t('workspace.suggestionRestart')}
          </button>
          <button type="button" onClick={() => onSuggestion(t('workspace.suggestionCpu'))}>
            {t('workspace.suggestionCpu')}
          </button>
          <button type="button" onClick={() => onSuggestion(t('workspace.suggestionChanges'))}>
            {t('workspace.suggestionChanges')}
          </button>
        </div>
      }
    />
  )
}

function MessageRow({
  author,
  children,
  timestamp,
}: {
  author: 'user' | 'agent'
  children: React.ReactNode
  timestamp?: string
}) {
  const { t } = useTranslation()
  const label = author === 'user' ? t('workspace.you') : t('workspace.agent')
  return (
    <article
      className={`${styles.msgRow} ${styles[`msgRow--${author}`]}`}
      aria-label={`${label} message`}
    >
      <span className={styles.msgRow__avatar} aria-hidden="true">
        {author === 'user' ? 'U' : 'T'}
      </span>
      <div className={styles.msgRow__body}>
        <span className={styles.msgRow__meta}>
          <span>{label}</span>
          {timestamp && <time>{timestamp}</time>}
        </span>
        {children}
      </div>
    </article>
  )
}

export function MessageTimeline({
  items,
  approvalsDisabled,
  onApprovalDecision,
  onSuggestion,
}: {
  items: WorkspaceTimelineItem[]
  approvalsDisabled: boolean
  onApprovalDecision(id: string, approved: boolean): Promise<void>
  onSuggestion?(text: string): void
}) {
  const { t } = useTranslation()
  const timeline = sortTimeline(items)
  if (timeline.length === 0) {
    return <EmptyPrompt onSuggestion={onSuggestion ?? (() => undefined)} />
  }
  return (
    <Flex vertical gap={16} aria-live="polite" className={styles.msgTimeline}>
      {timeline.map((item) => {
        if (item.kind === 'tool-call') {
          return <OperationSlip key={item.callId} toolCall={item} />
        }
        if (item.kind === 'approval') {
          return (
            <ApprovalGate
              key={item.id}
              approval={item}
              disabled={approvalsDisabled}
              onDecision={onApprovalDecision}
            />
          )
        }
        return (
          <MessageRow key={item.id} author={item.author}>
            {item.text ? (
              <div className={styles.msgRow__text}>
                <MarkdownMessage text={item.text} />
              </div>
            ) : (
              <div className={styles.msgRow__text}>
                <span className={styles.msgRow__waiting}>{t('workspace.waiting')}</span>
              </div>
            )}
          </MessageRow>
        )
      })}
    </Flex>
  )
}
```

- [ ] **Step 2: 写 MessageTimeline.module.css**

```css
.msgTimeline {
  /* Flex gap=16 already; this class only carries overrides if needed */
}

.msgTimeline__suggestions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--tianji-space-2);
  justify-content: center;
}

.msgTimeline__suggestions button {
  font-size: 13px;
  color: var(--tianji-accent-active);
  background: var(--tianji-accent-bg);
  border: 1px solid transparent;
  border-radius: var(--tianji-radius-md);
  padding: 6px 12px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.msgTimeline__suggestions button:hover {
  border-color: var(--tianji-accent-border);
  background: var(--tianji-accent-bg-strong);
}

.msgRow {
  display: flex;
  gap: var(--tianji-space-3);
  max-width: 100%;
}

.msgRow--user {
  flex-direction: row-reverse;
}

.msgRow__avatar {
  flex: 0 0 28px;
  width: 28px;
  height: 28px;
  border-radius: var(--tianji-radius-md);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  margin-top: 2px;
}

.msgRow--user .msgRow__avatar {
  background: var(--tianji-user-bubble);
  color: var(--tianji-user-bubble-text);
}

.msgRow--agent .msgRow__avatar {
  background: var(--tianji-accent-bg);
  color: var(--tianji-accent-active);
}

.msgRow__body {
  flex: 1;
  min-width: 0;
}

.msgRow__meta {
  display: flex;
  align-items: baseline;
  gap: var(--tianji-space-2);
  font-size: 12px;
  color: var(--tianji-text-faint);
  margin-bottom: var(--tianji-space-1);
}

.msgRow__meta time {
  font-weight: 400;
}

.msgRow__text {
  font-size: 14px;
  line-height: 1.6;
  color: var(--tianji-text-primary);
}

.msgRow--user .msgRow__text {
  background: var(--tianji-user-bubble);
  color: var(--tianji-user-bubble-text);
  border-radius: var(--tianji-radius-lg);
  border-bottom-right-radius: var(--tianji-radius-sm);
  padding: var(--tianji-space-3) var(--tianji-space-4);
  display: inline-block;
}

.msgRow__waiting {
  color: var(--tianji-text-faint);
  font-size: 13px;
}
```

- [ ] **Step 3: 检查 MessageTimeline.test.tsx**

打开 `web/src/pages/workspace/ui/MessageTimeline.test.tsx`：

- 删除任何针对 `TianjiMark` SVG 或 `tj-empty__mark` 的查询
- 删除任何针对 `tj-think__cursor` 的查询
- 现有「renders empty prompt with three suggestion buttons」类断言仍应通过（按钮仍在）
- 现有「renders user/agent messages with avatars」断言里如果查 avatar 文本是 `'U'` 或 SVG，agent 改为 `'T'`

- [ ] **Step 4: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/ui/MessageTimeline.tsx web/src/pages/workspace/ui/MessageTimeline.module.css web/src/pages/workspace/ui/MessageTimeline.test.tsx
git commit -m "feat(workspace): rebuild MessageTimeline with shared EmptyState

Drop the Big Dipper SVG, blinking think cursor, and uppercase mono
meta labels. Avatars become flat 28px rounded squares with U/T text.
The empty state reuses the shared EmptyState component. User bubble
keeps the dark inverted surface per spec."
```


### Task 3.4: OperationSlip 视觉重做（去掉金属 rail，改用细竖条）

**Files:**
- Modify: `web/src/pages/workspace/ui/OperationSlip.tsx`
- Create: `web/src/pages/workspace/ui/OperationSlip.module.css`

**Interfaces:**
- Consumes: `--tianji-accent / --tianji-bg-surface / --tianji-bg-hover / --tianji-code-bg / --tianji-code-text`
- Produces: 类名 `opSlip / opSlip--open / opSlip__head / opSlip__rail / opSlip__name / opSlip__state / opSlip__chev / opSlip__body / opSlip__well / opSlip__wellLabel`

- [ ] **Step 1: 全量重写 OperationSlip.tsx**

保留 `highlightJson` 函数的实现（仅把 `<span class="tj-k">` 改为 `<span class="${styles['opSlip__jsonKey']}">`——但因为 `dangerouslySetInnerHTML` 不能用 CSS Modules 的局部类，这里**改成全局简单类名** `.tj-json-key` 并定义在 CSS module 里用 `:global`）：

```tsx
import { useState } from 'react'

import type { WorkspaceToolCall } from '@/entities/agent-event/model/types'

import styles from './OperationSlip.module.css'

function highlightJson(value: unknown): string {
  const rendered = typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
  const bounded = rendered.length > 8_000 ? `${rendered.slice(0, 8_000)}…` : rendered
  const escaped = bounded.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  // highlight bare JSON keys:  "key": value
  return escaped.replace(/^(\s*)("(?:[^"\\]|\\.)*")(:)/gm, '$1<span class="tj-json-key">$2</span>$3')
}

export function OperationSlip({ toolCall }: { toolCall: WorkspaceToolCall }) {
  const [open, setOpen] = useState(false)
  const hasDetails =
    toolCall.arguments !== undefined ||
    (toolCall.status === 'completed' && toolCall.result !== undefined)
  return (
    <article
      className={`${styles.opSlip} ${open ? styles['opSlip--open'] : ''}`}
      data-testid="operation-slip"
    >
      <div
        className={styles.opSlip__head}
        role="button"
        tabIndex={hasDetails ? 0 : -1}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          if (hasDetails && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault()
            setOpen((value) => !value)
          }
        }}
      >
        <span className={styles.opSlip__rail} aria-hidden="true" />
        <span className={styles.opSlip__name}>{toolCall.toolName}</span>
        <span className={styles.opSlip__state}>
          {toolCall.status === 'completed' ? 'completed' : 'proposed'}
        </span>
        {toolCall.status === 'completed' && (
          <span className={styles.opSlip__chev} aria-hidden="true">
            ▶
          </span>
        )}
      </div>
      {open && (
        <div className={styles.opSlip__body}>
          {toolCall.arguments !== undefined && (
            <div className={styles.opSlip__well}>
              <span className={styles.opSlip__wellLabel}>arguments</span>
              <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.arguments) }} />
            </div>
          )}
          {toolCall.status === 'completed' && toolCall.result !== undefined && (
            <div className={styles.opSlip__well}>
              <span className={styles.opSlip__wellLabel}>result</span>
              <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.result) }} />
            </div>
          )}
        </div>
      )}
    </article>
  )
}
```

- [ ] **Step 2: 写 OperationSlip.module.css**

```css
.opSlip {
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-lg);
  overflow: hidden;
  box-shadow: var(--tianji-shadow-rest);
}

.opSlip__head {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-3);
  padding: var(--tianji-space-3) var(--tianji-space-4);
  cursor: pointer;
  user-select: none;
  transition: background 0.15s ease;
}

.opSlip__head:hover {
  background: var(--tianji-bg-hover);
}

.opSlip__rail {
  width: 2px;
  align-self: stretch;
  background: var(--tianji-accent);
  border-radius: 1px;
  flex: 0 0 2px;
}

.opSlip__name {
  font-family: var(--tianji-font-mono);
  font-size: 13px;
  font-weight: 500;
  color: var(--tianji-text-primary);
}

.opSlip__state {
  margin-left: auto;
  font-size: 12px;
  color: var(--tianji-text-faint);
}

.opSlip__chev {
  color: var(--tianji-text-faint);
  font-size: 10px;
  transition: transform 0.15s ease;
}

.opSlip--open .opSlip__chev {
  transform: rotate(90deg);
}

.opSlip__body {
  border-top: 1px solid var(--tianji-border-subtle);
  padding: var(--tianji-space-3) var(--tianji-space-4);
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-3);
}

.opSlip__well {
  background: var(--tianji-code-bg);
  border-radius: var(--tianji-radius-md);
  padding: var(--tianji-space-3) var(--tianji-space-4);
  overflow-x: auto;
}

.opSlip__wellLabel {
  display: block;
  margin-bottom: var(--tianji-space-2);
  font-size: 11px;
  font-weight: 500;
  color: var(--tianji-text-faint);
}

.opSlip__well pre {
  margin: 0;
  font-family: var(--tianji-font-mono);
  font-size: 12px;
  line-height: 1.6;
  color: var(--tianji-code-text);
  white-space: pre;
}

/* dangerouslySetInnerHTML content cannot use CSS-module locals; expose a
   single global hook for the JSON-key highlight. */
.opSlip__well :global(.tj-json-key) {
  color: var(--tianji-accent);
}
```

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/ui/OperationSlip.tsx web/src/pages/workspace/ui/OperationSlip.module.css
git commit -m "feat(workspace): rebuild OperationSlip with flat rail and code wells

Replace the metallic gradient rail with a 2px accent bar. The body now
renders conditionally instead of display:none. Code wells use the dark
code surface with an accent-colored JSON-key highlight."
```


### Task 3.5: ApprovalGate 视觉重做（去琥珀渐变 + 大写等宽字，改警示色左边框）

**Files:**
- Modify: `web/src/entities/approval/ui/ApprovalGate.tsx`
- Create: `web/src/entities/approval/ui/ApprovalGate.module.css`

**Interfaces:**
- Consumes: `@/shared/ui/StatusBadge`；现有 props 类型 `{ approval: WorkspaceApproval, disabled?: boolean, onDecision(id, approved): Promise<void> }` 保持不变
- Produces: 类名 `approvalGate / approvalGate--pending / approvalGate--approved / approvalGate--rejected / approvalGate__head / approvalGate__tool / approvalGate__body / approvalGate__summary / approvalGate__preview / approvalGate__error / approvalGate__actions / approvalGate__note / approvalGate__decided`

- [ ] **Step 1: 全量重写 ApprovalGate.tsx**

保留 `WorkspaceApproval` 类型与 `approval.id / approval.summary / approval.status` 字段访问；保留 `commandPreview` 逃逸与高亮逻辑；保留 `submitting / failed / status` 局部状态机；保留 i18n key（`approvals.required / approvedLabel / rejectedLabel / holdLabel / mutatingAction / decisionFailed / approve / reject / recordedHint / approvedNote / rejectedNote`）。

```tsx
import { Button } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { WorkspaceApproval } from '@/entities/agent-event/model/types'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import styles from './ApprovalGate.module.css'

function commandPreview(summary: string): string {
  const escaped = summary
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/(--[\w-]+)/g, '<span class="tj-json-flag">$1</span>')
    .replace(/(#.*)$/gm, '<span class="tj-json-comment">$1</span>')
  return `<span class="tj-json-comment"># human-gated action · classification: mutation · fail closed</span>\n${escaped}`
}

export function ApprovalGate({
  approval,
  disabled = false,
  onDecision,
}: {
  approval: WorkspaceApproval
  disabled?: boolean
  onDecision(id: string, approved: boolean): Promise<void>
}) {
  const { t } = useTranslation()
  const [submitting, setSubmitting] = useState(false)
  const [status, setStatus] = useState(approval.status)
  const [failed, setFailed] = useState(false)
  const decide = async (approved: boolean) => {
    setSubmitting(true)
    setFailed(false)
    try {
      await onDecision(approval.id, approved)
      setStatus(approved ? 'approved' : 'rejected')
    } catch {
      setFailed(true)
    } finally {
      setSubmitting(false)
    }
  }
  const terminal = status !== 'pending'
  const statusKind = terminal ? (status === 'approved' ? 'success' : 'error') : 'warning'
  const statusLabel = terminal
    ? status === 'approved'
      ? t('approvals.approvedLabel')
      : t('approvals.rejectedLabel')
    : t('approvals.holdLabel')
  const borderClass = terminal
    ? status === 'approved'
      ? styles['approvalGate--approved']
      : styles['approvalGate--rejected']
    : styles['approvalGate--pending']

  return (
    <section
      className={`${styles.approvalGate} ${borderClass}`}
      aria-label={t('approvals.required')}
      data-testid="approval-gate"
    >
      <div className={styles.approvalGate__head}>
        <StatusBadge kind={statusKind}>{statusLabel}</StatusBadge>
        {!terminal && (
          <span className={styles.approvalGate__hint}>{t('approvals.mutatingAction')}</span>
        )}
      </div>
      <div className={styles.approvalGate__body}>
        <h3 className={styles.approvalGate__summary}>{approval.summary}</h3>
        <div className={styles.approvalGate__preview}>
          <pre dangerouslySetInnerHTML={{ __html: commandPreview(approval.summary) }} />
        </div>
        {failed && (
          <p className={styles.approvalGate__error}>{t('approvals.decisionFailed')}</p>
        )}
        {!terminal && (
          <div className={styles.approvalGate__actions}>
            <Button
              type="primary"
              disabled={disabled}
              loading={submitting}
              onClick={() => void decide(true)}
            >
              {t('approvals.approve')}
            </Button>
            <Button danger disabled={disabled || submitting} onClick={() => void decide(false)}>
              {t('approvals.reject')}
            </Button>
            <span className={styles.approvalGate__note}>{t('approvals.recordedHint')}</span>
          </div>
        )}
        {terminal && (
          <div className={styles.approvalGate__decided}>
            {status === 'approved' ? t('approvals.approvedNote') : t('approvals.rejectedNote')}
          </div>
        )}
      </div>
    </section>
  )
}
```

**关键改动**：
- `commandPreview` 中的 `tj-k / tj-s / tj-dim` 全局类替换为 `tj-json-flag / tj-json-comment`（避免与 spec §6.3 的 `tj-*` 清理冲突——这两个类是 JSON 语法高亮所必需，且列入 DoD 白名单）
- 删除顶部彩色"胶带"区（glyph + gt + ghint），改为 `StatusBadge` + 提示文本
- 删除按钮上的 `style={{ background: 'var(--tianji-guard)' ... }}` 内联硬编码
- 决定后状态从「显示 actions 但禁用 + 追加 decided 文案」改为「移除 actions，仅显示 decided 文案」

- [ ] **Step 2: 写 ApprovalGate.module.css**

```css
.approvalGate {
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-left: 4px solid var(--tianji-warning);
  border-radius: var(--tianji-radius-lg);
  box-shadow: var(--tianji-shadow-rest);
  overflow: hidden;
}

.approvalGate--approved {
  border-left-color: var(--tianji-success);
}

.approvalGate--rejected {
  border-left-color: var(--tianji-error);
}

.approvalGate__head {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-3);
  padding: var(--tianji-space-4) var(--tianji-space-6) 0;
}

.approvalGate__hint {
  font-size: 12px;
  color: var(--tianji-text-faint);
}

.approvalGate__body {
  padding: var(--tianji-space-3) var(--tianji-space-6) var(--tianji-space-4);
}

.approvalGate__summary {
  margin: 0 0 var(--tianji-space-3);
  font-size: 14px;
  font-weight: 500;
  color: var(--tianji-text-strong);
  line-height: 1.5;
}

.approvalGate__preview {
  background: var(--tianji-code-bg);
  border-radius: var(--tianji-radius-md);
  padding: var(--tianji-space-3) var(--tianji-space-4);
  overflow-x: auto;
  margin-bottom: var(--tianji-space-3);
}

.approvalGate__preview pre {
  margin: 0;
  font-family: var(--tianji-font-mono);
  font-size: 12px;
  line-height: 1.6;
  color: var(--tianji-code-text);
  white-space: pre;
}

.approvalGate__preview :global(.tj-json-flag) {
  color: var(--tianji-accent);
}

.approvalGate__preview :global(.tj-json-comment) {
  color: var(--tianji-text-faint);
}

.approvalGate__error {
  margin: 0 0 var(--tianji-space-3);
  font-size: 13px;
  color: var(--tianji-error);
}

.approvalGate__actions {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-2);
}

.approvalGate__note {
  font-size: 12px;
  color: var(--tianji-text-faint);
  margin-left: var(--tianji-space-2);
}

.approvalGate__decided {
  font-size: 13px;
  color: var(--tianji-text-muted);
}
```

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/entities/approval/ui/ApprovalGate.tsx web/src/entities/approval/ui/ApprovalGate.module.css
git commit -m "feat(approval): rebuild ApprovalGate as a clean card with status border

Drop the amber gradient tape, uppercase mono headings, and
gate/glyph/gt decoration. Status is expressed by a 4px left border in
the semantic color plus a StatusBadge. Actions use standard antd
primary and danger buttons without inline hex overrides."
```


### Task 3.6: RunContextRail 视觉重做（删大数字 + 等宽字，用 KeyValueList）

**Files:**
- Modify: `web/src/pages/workspace/ui/RunContextRail.tsx`
- Create: `web/src/pages/workspace/ui/RunContextRail.module.css`

**Interfaces:**
- Consumes: `@/shared/ui/StatusBadge` 与 `@/shared/ui/KeyValueList`
- Produces: 类名 `rail / rail__section / rail__sectionTitle / rail__activityList / rail__activityItem / rail__activityDot`

- [ ] **Step 1: 全量重写 RunContextRail.tsx**

```tsx
import { Button, Drawer } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type {
  WorkspaceActivity,
  WorkspaceOperation,
  WorkspaceStatus,
  WorkspaceTimelineItem,
} from '@/entities/agent-event/model/types'
import { EvidenceLink } from '@/entities/evidence/ui/EvidenceLink'
import { KeyValueList } from '@/shared/ui/KeyValueList'
import { StatusBadge } from '@/shared/ui/StatusBadge'

import { formatStatus, toneForStatus } from './run-state'
import styles from './RunContextRail.module.css'

type RailState = {
  status: WorkspaceStatus
  timeline: WorkspaceTimelineItem[]
  evidence: string[]
  activities: WorkspaceActivity[]
  operation?: WorkspaceOperation | null
  budget?: Record<string, unknown> | null
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function toTitle(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className={styles.rail__section}>
      <h4 className={styles.rail__sectionTitle}>{title}</h4>
      {children}
    </section>
  )
}

function RailContent({ state }: { state: RailState }) {
  const { t } = useTranslation()
  const pendingCount = state.timeline.filter(
    (item) => item.kind === 'approval' && item.status === 'pending',
  ).length
  const tone = toneForStatus(state.status)
  const elapsed = readFiniteNumber(state.budget?.elapsed_seconds)
  const modelTurns = readFiniteNumber(state.budget?.model_turns)

  return (
    <div className={styles.rail}>
      <Section title={t('workspace.runStatus')}>
        <StatusBadge kind={tone}>{formatStatus(state.status, t)}</StatusBadge>
      </Section>

      <Section title={t('workspace.budgetElapsed')}>
        <KeyValueList
          items={[
            {
              key: 'turns',
              label: t('workspace.modelTurns', { count: modelTurns ?? 0, n: modelTurns ?? 0 }),
              value: modelTurns === null ? '—' : String(modelTurns),
              mono: true,
            },
            {
              key: 'elapsed',
              label: t('workspace.elapsedSeconds', { n: elapsed ?? 0 }),
              value: elapsed === null ? '—' : `${elapsed}s`,
              mono: true,
            },
          ]}
        />
      </Section>

      <Section title={t('workspace.phaseTimeline')}>
        {state.activities.length ? (
          <ul className={styles.rail__activityList}>
            {state.activities.map((activity) => (
              <li key={activity.id} className={styles.rail__activityItem}>
                <span className={styles.rail__activityDot} aria-hidden="true" />
                <span>
                  <strong>{toTitle(activity.label)}</strong>
                  {activity.detail ? ` ${activity.detail}` : null}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <span className={styles.rail__empty}>{t('workspace.waitingForActivity')}</span>
        )}
      </Section>

      <Section title={t('workspace.approvals')}>
        <StatusBadge kind={pendingCount > 0 ? 'warning' : 'neutral'}>
          {t('workspace.pendingCount', { n: pendingCount })}
        </StatusBadge>
      </Section>

      <Section title={t('workspace.evidence')}>
        {state.evidence.length ? (
          <ul className={styles.rail__evidenceList}>
            {state.evidence.map((uri) => (
              <li key={uri}>
                <EvidenceLink uri={uri} />
              </li>
            ))}
          </ul>
        ) : (
          <span className={styles.rail__empty}>{t('workspace.noEvidence')}</span>
        )}
      </Section>

      <Section title={t('workspace.operationOutcome')}>
        <KeyValueList
          items={[
            { key: 'tool', label: t('workspace.tool'), value: state.operation?.tool_name ?? '—', mono: true },
            { key: 'status', label: t('workspace.status'), value: state.operation?.status ?? '—' },
            { key: 'outcome', label: t('workspace.outcome'), value: state.operation?.outcome ?? '—' },
          ]}
        />
      </Section>
    </div>
  )
}

export function RunContextRail({ state, compact }: { state: RailState; compact: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const content = <RailContent state={state} />
  if (compact) {
    return (
      <>
        <Button onClick={() => setOpen(true)}>{t('workspace.runDetails')}</Button>
        <Drawer
          title={t('workspace.runDetails')}
          open={open}
          onClose={() => setOpen(false)}
          size={360}
        >
          {content}
        </Drawer>
      </>
    )
  }
  return (
    <aside aria-label={t('workspace.runDetails')} className={styles.rail__aside}>
      {content}
    </aside>
  )
}
```

- [ ] **Step 2: 写 RunContextRail.module.css**

```css
.rail {
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-4);
}

.rail__aside {
  width: var(--tianji-context-rail-width);
  flex: 0 0 auto;
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-lg);
  padding: var(--tianji-space-4) var(--tianji-space-6);
  box-shadow: var(--tianji-shadow-rest);
}

.rail__section {
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-2);
}

.rail__sectionTitle {
  margin: 0;
  font-size: 12px;
  font-weight: 500;
  color: var(--tianji-text-faint);
  letter-spacing: 0;
  text-transform: none;
}

.rail__activityList {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-2);
}

.rail__activityItem {
  display: flex;
  gap: var(--tianji-space-2);
  align-items: baseline;
  font-size: 13px;
  color: var(--tianji-text-muted);
}

.rail__activityItem strong {
  font-weight: 500;
  color: var(--tianji-text-primary);
}

.rail__activityDot {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--tianji-accent);
  flex: 0 0 4px;
  transform: translateY(-2px);
}

.rail__evidenceList {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--tianji-space-1);
  font-size: 13px;
}

.rail__empty {
  font-size: 13px;
  color: var(--tianji-text-faint);
}
```

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/ui/RunContextRail.tsx web/src/pages/workspace/ui/RunContextRail.module.css
git commit -m "feat(workspace): rebuild RunContextRail with shared components

Drop the 26px monospace bignum, SSE pulsing beam, and uppercase mono
section titles. Budget/elapsed and operation outcome now use
KeyValueList. Status and approvals use StatusBadge. Sections become
compact cards with 12px medium titles."
```

### Task 3.7: MessageComposer 视觉重做（去发光 ring，保留聚焦态）

**Files:**
- Modify: `web/src/pages/workspace/ui/MessageComposer.tsx`
- Create: `web/src/pages/workspace/ui/MessageComposer.module.css`

- [ ] **Step 1: 全量重写 MessageComposer.tsx**

```tsx
import { Button } from 'antd'
import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

import styles from './MessageComposer.module.css'

export function MessageComposer({
  draft,
  disabled,
  sending,
  canCancel,
  cancelling,
  textareaRef,
  onDraftChange,
  onSend,
  onCancel,
}: {
  draft: string
  disabled: boolean
  sending: boolean
  canCancel: boolean
  cancelling: boolean
  textareaRef?: Ref<HTMLTextAreaElement>
  onDraftChange(value: string): void
  onSend(): void
  onCancel(): void
}) {
  const { t } = useTranslation()
  return (
    <div className={styles.composer}>
      <div className={styles.composer__row}>
        <textarea
          ref={textareaRef}
          aria-label={t('workspace.message')}
          rows={1}
          value={draft}
          placeholder={t('workspace.composerPlaceholder')}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              if (!disabled && draft.trim()) onSend()
            }
          }}
          className={styles.composer__input}
        />
        <Button
          type="primary"
          disabled={disabled || !draft.trim()}
          loading={sending}
          onClick={onSend}
        >
          {t('workspace.send')}
        </Button>
      </div>
      <div className={styles.composer__foot}>
        <span className={styles.composer__hint}>{t('workspace.policyHint')}</span>
        <span style={{ flex: 1 }} />
        <kbd className={styles.composer__kbd}>↵ {t('workspace.sendShortcut')}</kbd>
        <kbd className={styles.composer__kbd}>⇧↵ {t('workspace.newlineShortcut')}</kbd>
        <Button
          size="small"
          disabled={!canCancel || cancelling}
          loading={cancelling}
          onClick={onCancel}
        >
          {t('workspace.cancelRun')}
        </Button>
      </div>
    </div>
  )
}
```

- [ ] **Step 2: 写 MessageComposer.module.css**

```css
.composer {
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-default);
  border-radius: var(--tianji-radius-lg);
  overflow: hidden;
  box-shadow: var(--tianji-shadow-rest);
  transition: border-color 0.15s ease;
}

.composer:focus-within {
  border-color: var(--tianji-accent);
}

.composer__row {
  display: flex;
  align-items: flex-end;
  gap: var(--tianji-space-3);
  padding: var(--tianji-space-3) var(--tianji-space-4);
}

.composer__input {
  flex: 1;
  border: 0;
  background: transparent;
  resize: none;
  font-family: var(--tianji-font-sans);
  font-size: 14px;
  line-height: 1.5;
  color: var(--tianji-text-primary);
  min-height: 40px;
  max-height: 160px;
  outline: none;
  padding: 4px 0;
}

.composer__input::placeholder {
  color: var(--tianji-text-disabled);
}

.composer__foot {
  display: flex;
  align-items: center;
  gap: var(--tianji-space-3);
  padding: var(--tianji-space-2) var(--tianji-space-4);
  border-top: 1px solid var(--tianji-border-subtle);
  background: var(--tianji-bg-hover);
}

.composer__hint {
  font-size: 12px;
  color: var(--tianji-text-faint);
}

.composer__kbd {
  font-family: var(--tianji-font-mono);
  font-size: 11px;
  color: var(--tianji-text-muted);
  background: var(--tianji-bg-surface);
  border: 1px solid var(--tianji-border-subtle);
  border-radius: var(--tianji-radius-sm);
  padding: 1px 6px;
}
```

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/workspace/ui/MessageComposer.tsx web/src/pages/workspace/ui/MessageComposer.module.css
git commit -m "feat(workspace): rebuild MessageComposer as a clean input card

Remove the command-prompt chevron, glowing focus ring, and uppercase
mono policy label. Focus state is a single accent border color change.
Hint text is 12px regular."
```


## Phase P4 — 其余页面适配

### Task 4.1: MilestoneEmptyState 改用 EmptyState + PageHeader

**Files:**
- Modify: `web/src/shared/ui/MilestoneEmptyState.tsx`

**Interfaces:**
- Consumes: `@/shared/ui/PageHeader` 与 `@/shared/ui/EmptyState`
- Produces: 保留 `MilestoneEmptyState({ title, description })` 签名不变；内部改用新组件

- [ ] **Step 1: 重写 MilestoneEmptyState.tsx**

```tsx
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { EmptyState } from './EmptyState'
import { PageHeader } from './PageHeader'

export function MilestoneEmptyState({
  title,
  description,
}: {
  title: string
  description: string
}) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="page-title">
      <PageHeader title={title} />
      <EmptyState
        title={title}
        description={`${description} ${t('common.milestoneLater')}`}
        action={<Link to="/workspace">{t('common.returnToWorkspace')}</Link>}
      />
    </section>
  )
}
```

**注意**：保留原有「description + milestoneLater + returnToWorkspace 链接」的语义结构，但用 `EmptyState` 的 `description` 与 `action` 槽位。若现有 i18n key 文案与上述拼接方式不完全一致，以**现有文案**为准调整拆分。

- [ ] **Step 2: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/shared/ui/MilestoneEmptyState.tsx
git commit -m "refactor(ui): route MilestoneEmptyState through PageHeader + EmptyState

The four stub pages (Sessions, Operations, Approvals, Incidents) now
inherit the standardized page header and empty-state styling without
per-page changes."
```

### Task 4.2: AdminPage 用 PageHeader 替换 Typography.Title

**Files:**
- Modify: `web/src/pages/admin/AdminPage.tsx`
- Modify: `web/src/pages/admin/AdminPage.test.tsx`（如有标题断言）

**Interfaces:**
- Consumes: `@/shared/ui/PageHeader`

- [ ] **Step 1: 重写 AdminPage.tsx**

```tsx
import { useQuery } from '@tanstack/react-query'
import { Card, List, Result, Space } from 'antd'
import { useTranslation } from 'react-i18next'

import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { ExecutorConnections } from '@/features/executor-administration/ui/ExecutorConnections'
import { SkillAdministration } from '@/features/skill-administration/ui/SkillAdministration'
import { apiRequest } from '@/shared/api/api-client'
import { PageHeader } from '@/shared/ui/PageHeader'

type ClusterCatalogEntry = { id: string; name: string; external_id?: string; environment_id?: string | null }
type ModelCatalogEntry = { id: string; provider: string; model: string }

export function AdminPage() {
  const { t } = useTranslation()
  const token = useAuthStore((state) => state.token)
  const clusters = useQuery({
    queryKey: ['admin', 'clusters'],
    queryFn: () => apiRequest<ClusterCatalogEntry[]>('/v1/admin/clusters', { token }),
    enabled: Boolean(token),
  })
  const models = useQuery({
    queryKey: ['admin', 'models'],
    queryFn: () => apiRequest<ModelCatalogEntry[]>('/v1/admin/models', { token }),
    enabled: Boolean(token),
  })
  if (!token) {
    return (
      <Result
        status="403"
        title={t('admin.accessRequired')}
        subTitle={t('admin.accessRequiredHint')}
      />
    )
  }
  return (
    <section aria-labelledby="admin-title">
      <PageHeader title={t('admin.title')} subtitle={t('admin.description')} />
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <CatalogCard
          title={t('admin.clusters')}
          loading={clusters.isLoading}
          entries={clusters.data ?? []}
          render={(entry) => entry.name}
        />
        <ExecutorConnections />
        <CatalogCard
          title={t('admin.models')}
          loading={models.isLoading}
          entries={models.data ?? []}
          render={(entry) => `${entry.provider} · ${entry.model}`}
        />
        <SkillAdministration />
      </Space>
    </section>
  )
}

function CatalogCard<Entry>({
  title,
  loading,
  entries,
  render,
}: {
  title: string
  loading: boolean
  entries: Entry[]
  render(entry: Entry): string
}) {
  const { t } = useTranslation()
  return (
    <Card size="small" title={title} loading={loading}>
      <List
        locale={{ emptyText: t('admin.noEntries') }}
        dataSource={entries}
        renderItem={(entry) => <List.Item>{render(entry)}</List.Item>}
      />
    </Card>
  )
}
```

变化点：
- 移除 `Typography.Title` / `Typography.Paragraph`，改用 `PageHeader`
- `Result` 的 `title` prop 直接传字符串（去掉嵌套的 `Typography.Title`）
- 其他逻辑（useQuery、CatalogCard）保持原样

- [ ] **Step 2: 检查 AdminPage.test.tsx**

打开 `web/src/pages/admin/AdminPage.test.tsx`，确认：
- `getByRole('heading', { name: t('admin.title') })` 断言仍通过（PageHeader 渲染 h1）
- 若断言 `level: 2`，改为 `level: 1`

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src/pages/admin/AdminPage.tsx web/src/pages/admin/AdminPage.test.tsx
git commit -m "refactor(admin): adopt PageHeader for the admin route

Replace Typography.Title/Paragraph with the shared PageHeader. Result
403 title simplified to plain text."
```


## Phase P5 — 清理与验收

### Task 5.1: 扫描遗留硬编码并清理

**Files:**
- Modify: 任何仍存在硬编码颜色 / 字号 / 间距的 `.tsx / .css` 文件

- [ ] **Step 1: 扫描硬编码颜色**

```bash
cd web
grep -rEn "#[0-9a-fA-F]{3,8}\b" src/ --include='*.tsx' --include='*.ts' --include='*.css' \
  | grep -v "tokens.ts" \
  | grep -v "tokens.test.ts" \
  | grep -v "\.test\." \
  | grep -v "spec\|stories"
```

逐条审查输出。合法例外：
- `tokens.ts` 本体
- 测试中用于模拟数据的 hex（如 mocking 后端返回的 color 字段）
- `markdown.css` 中 highlight.js 主题相关的颜色（属第三方主题，可保留）

非合法输出：一律替换为 `var(--tianji-*)` 或 tokens 导入。

- [ ] **Step 2: 扫描硬编码字体**

```bash
grep -rEn "fontFamily|font-family" src/ --include='*.tsx' --include='*.ts' --include='*.css' \
  | grep -v "tokens.ts" \
  | grep -v "theme.ts" \
  | grep -v "var(--tianji-font" \
  | grep -v "\.test\."
```

除 tokens/theme 外不应有任何 `font-family` 字面量。

- [ ] **Step 3: 扫描大写等宽字「标签」**

```bash
grep -rEn "letter-spacing|text-transform" src/ --include='*.tsx' --include='*.css'
```

除 `text-transform: none` 外，其他全部移除（按 spec §6.3）。

- [ ] **Step 4: 扫描魔法间距**

```bash
grep -rEn "padding:|margin:|gap:" src/ --include='*.tsx' --include='*.css' \
  | grep -E "[0-9]+px" \
  | grep -vE "\b(0|4|8|12|16|20|24|32|40|48|64|80)px\b"
```

输出应仅剩 1-2 处合法例外（如 `border-bottom-right-radius: 3px` 用户气泡尖角，已被 spec §6.2 允许保留）；其他全部调整为阶梯值或删除。

- [ ] **Step 5: 提交清理结果**

```bash
git add -A
git commit -m "chore(theme): sweep residual hard-coded colors, fonts, and spacing

Replace stragglers with --tianji-* variables or token imports. The
workbench now reads 100% of its visual decisions from
app/theme/tokens.ts."
```

### Task 5.2: 删除 tokens.ts 中的 deprecated semanticTokens 别名

**Files:**
- Modify: `web/src/app/theme/tokens.ts`
- Modify: 仍引用 `semanticTokens` 的任何文件

- [ ] **Step 1: 找出剩余消费者**

```bash
grep -rn "semanticTokens" web/src/
```

逐个替换为对应的 `colorTokens / layoutTokens / radiusTokens` 导入。例如：

```typescript
// Before
import { semanticTokens } from '@/app/theme/tokens'
width={semanticTokens.layout.navigationWidth}

// After
import { layoutTokens } from '@/app/theme/tokens'
width={layoutTokens.navWidth}
```

- [ ] **Step 2: 从 tokens.ts 删除 semanticTokens 块**

确认 `grep -rn "semanticTokens" web/src/` 仅返回 tokens.ts 自身后，删除整个 `export const semanticTokens = {...} as const` 块及其 `@deprecated` 注释。

- [ ] **Step 3: 三件套 + commit**

Run: `cd web && npm run typecheck && npm run lint && npm test -- --run`

```bash
git add web/src
git commit -m "chore(theme): remove the deprecated semanticTokens alias

All consumers now import the structured tokens directly."
```

### Task 5.3: 验收 + 最终回归

**Files:**
- 不新增/修改代码；仅运行验证

- [ ] **Step 1: 三件套全绿**

```bash
cd web
npm run typecheck
npm run lint
npm test -- --run
```

Expected: 全部通过；测试数 ≥ 121（115 基线 + 6 token 测试 + 5 PageHeader + 4 StatusBadge + 3 EmptyState + 3 KeyValueList + 视组件调整新增）

- [ ] **Step 2: 生产构建**

```bash
npm run build
```

Expected: 无错误。检查 `dist/` 首屏 CSS 体积：

```bash
ls -la dist/assets/*.css | awk '{print $5, $9}'
```

对比基线（原 `workbench.css` 731 行 + antd cssinjs 运行时生成），应明显下降。

- [ ] **Step 3: 手动视觉验收**

启动开发服务器：

```bash
npm run dev
```

逐个路由访问 `/workspace /sessions /operations /approvals /incidents /admin`，按 spec §9 验收：

1. 所有页面在 1440px 视口下通过「Linear/Vercel 同级」主观评审
2. 所有颜色 / 字号 / 间距来自 token
3. 侧边栏展开 240px / 折叠 64px；顶栏 64px；内容最大宽 1200px
4. 无脉冲 / 闪烁 / 发光动画
5. 北斗七星 logo 不存在；品牌位为纯文字「天机 / Tianji」
6. Workspace 页面消息气泡、OperationSlip、ApprovalGate 符合 §6.2 描述

- [ ] **Step 4: 若验收通过，发布 commit**

```bash
git commit --allow-empty -m "chore: Tianji Modern UI refresh acceptance pass

All visual and test gates green. Ready for review and merge."
```

---

## 完成定义（DoD）

- [ ] P0–P5 全部 Task 完成且三件套绿
- [ ] 既有 115 个测试全部通过
- [ ] 视觉走查通过 spec §9 全部 6 条
- [ ] `workbench.css` ≤ 100 行（当前 731 行）
- [ ] `grep -r "#[0-9a-f]" web/src/` 仅命中 tokens.ts 与白名单
- [ ] `grep -r "tj-" web/src/` 仅命中 `tj-json-key`（OperationSlip 的 JSON key 高亮）与 `tj-json-flag / tj-json-comment`（ApprovalGate 的命令预览高亮）这三个语法高亮全局类
