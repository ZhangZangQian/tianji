# Tianji Modern UI 重设计

日期：2026-08-06
状态：待评审

## 1. 背景与目标

当前 Tianji 工作台的前端视觉由两层叠加而成：

1. **Ant Design v6 默认皮**——来自 `theme.ts` 的种子 token 与组件覆写
2. **Mission-log 自定义层**——`workbench.css` 中 856 行的 `tj-*` 自定义类（IBM Plex 字体、teal/amber 双色系统、北斗七星 logo、星轨动画、深色代码"井"、琥珀色审批"门"、脉冲状态点等）

两层混用导致四个并存的问题，已由用户确认：

- **风格不统一**：自定义组件与原生 antd 组件在字体、间距、色彩上互相打架
- **缺乏品牌辨识度**：mission-log 的"工业仪表盘"气质对运维工具而言偏老气
- **信息密度失衡**：内容最大宽度 760px、装饰元素过多、现代宽屏适配不足
- **观感陈旧**：与 Linear / Vercel / Stripe 等当代 SaaS 工具的精致度差距明显

目标：以 Linear / Vercel 路线的现代 SaaS 视觉为参照，对 Tianji 前端做一次系统性视觉重做，达到「不丑、专业、可自豪」的水平。

非目标：

- 不改任何路由、数据流、SSE、审批逻辑、i18n 字符串
- 不引入新的运行时依赖（除字体文件外）
- 不动后端

## 2. 已确认的需求

- **方向**：方案 A「彻底重做」—— 抛弃所有 `tj-*` 自定义样式，回到设计 token 层面重做
- **品牌个性**：彻底现代 SaaS 风（Linear / Vercel / Stripe），「天机」仅作为文字 logo 出现，不保留星象叙事
- **深色模式**：浅色为主，token 系统预留深色（不在本次实现深色 UI，但所有颜色必须通过变量驱动，避免后期返工）
- **基线分支**：`feat/ui-modern-refresh`（worktree 在 `.worktrees/feat-ui-modern/`）
- **已废弃**：`2026-08-06-ant-design-pro-frontend-refresh-design.md`（Ant Design Pro 方向）

## 3. 设计原则

按重要性排序。任何冲突时以前面的原则为准。

1. **Clarity（清晰）**——信息层级靠排版和留白，不靠颜色和阴影。一眼找到最重要的东西。
2. **Density with Air（有呼吸感的密度）**——运维工具必须承载高密度信息，但每个元素之间要有精确计算的留白。拥挤 ≠ 紧凑。
3. **Restraint（克制）**——一个屏幕只允许一个视觉焦点。装饰元素数量趋近零。颜色仅用于表达状态和行动。
4. **Precision（精确）**——所有间距、字号、圆角、阴影来自 token，不允许魔法数字。

## 4. Token 系统

所有视觉决策的唯一来源。替代现有 `app/theme/tokens.ts` 的全部内容。

### 4.1 色彩

#### 中性色阶（12 阶灰）

以 oklch 等感知亮度阶梯，浅色模式定义如下。深色模式按 §4.6 规则映射。

| Token | Hex | 用途 |
|---|---|---|
| `gray-1` | `#FCFCFD` | 页面主背景（canvas） |
| `gray-2` | `#F9FAFB` | 卡片 / 面板背景（surface） |
| `gray-3` | `#F3F4F6` | hover 背景、表头背景 |
| `gray-4` | `#E5E7EB` | 分隔线（border-subtle） |
| `gray-5` | `#D1D5DB` | 强分隔线（border-default）、禁用边框 |
| `gray-6` | `#9CA3AF` | 占位文字、禁用文字 |
| `gray-7` | `#6B7280` | 三级文字（caption、辅助说明） |
| `gray-8` | `#4B5563` | 二级文字（muted） |
| `gray-9` | `#1F2937` | 一级文字（body） |
| `gray-10` | `#111827` | 强调文字（标题） |
| `gray-11` | `#030712` | 高对比文字（仅 logo / 关键标题） |
| `gray-12` | `#000000` | 不用，保留 |

#### 主色（brand accent）

线性、现代的蓝紫，取代现有 teal `#0E7490`。

| Token | Hex | 用途 |
|---|---|---|
| `accent-1` | `#EEF0FF` | 选中背景、链接 hover 背景 |
| `accent-2` | `#E0E3FF` | 强调背景（badge 底、tag 底） |
| `accent-3` | `#C7CCFF` | 边框（focus ring 外圈） |
| `accent-9` | `#5E6AD2` | **主色**——主要按钮、链接、激活态 |
| `accent-10` | `#4F56C4` | 主色 hover |
| `accent-11` | `#3F46A8` | 主色 active |

参照 Linear 的品牌色 `#5E6AD2`。

#### 语义色

| 语义 | Light | 用途 |
|---|---|---|
| `success` | `#10B981` | 成功状态、运行通过 |
| `success-bg` | `#ECFDF5` | 成功提示背景 |
| `warning` | `#F59E0B` | 待审批、潜在风险 |
| `warning-bg` | `#FFFBEB` | 警告提示背景 |
| `error` | `#EF4444` | 失败、错误、危险操作 |
| `error-bg` | `#FEF2F2` | 错误提示背景 |
| `info` | `#3B82F6` | 提示信息 |
| `info-bg` | `#EFF6FF` | 信息提示背景 |

#### 特殊表面

| Token | Hex | 用途 |
|---|---|---|
| `user-bubble` | `gray-10` `#111827` | 用户消息气泡 |
| `user-bubble-text` | `gray-1` `#FCFCFD` | 用户气泡文字 |
| `code-bg` | `gray-10` `#111827` | 代码块背景 |
| `code-text` | `#E5E7EB` | 代码块文字 |

### 4.2 字体

```css
--font-sans: 'Inter', -apple-system, 'PingFang SC', 'Noto Sans SC',
             'Microsoft YaHei', sans-serif;
--font-mono: 'JetBrains Mono', ui-monospace, 'SF Mono', 'Cascadia Mono',
             Menlo, Consolas, monospace;
```

字体文件通过 Google Fonts / Fontsource 自托管引入（仅 Inter 400/500/600 + JetBrains Mono 400/500）。中文字体走系统栈，不打字体文件。

**废弃**：IBM Plex Sans / IBM Plex Mono。

#### 字号阶梯（Major Third 1.25）

| Token | px | 用途 |
|---|---|---|
| `text-xs` | 12 | caption、辅助标签、表格次要列 |
| `text-sm` | 13 | 表格正文、密集列表 |
| `text-base` | 14 | 正文、表单、按钮（**默认**） |
| `text-md` | 16 | 段落强调、卡片标题 |
| `text-lg` | 18 | 页面小节标题 |
| `text-xl` | 20 | 页面标题 |
| `text-2xl` | 24 | 大页面标题 |
| `text-3xl` | 30 | 数据大屏数字、空状态主标题 |
| `text-4xl` | 36 | 几乎不用，仅特殊营销位 |

字重：仅用 `400`（regular）/ `500`（medium）/ `600`（semibold）。**禁止** 700+。

### 4.3 间距（4px 基础网格）

| Token | px |
|---|---|
| `space-1` | 4 |
| `space-2` | 8 |
| `space-3` | 12 |
| `space-4` | 16 |
| `space-5` | 20 |
| `space-6` | 24 |
| `space-8` | 32 |
| `space-10` | 40 |
| `space-12` | 48 |
| `space-16` | 64 |
| `space-20` | 80 |

禁止出现 5、7、9、10、11、13、14、15、17、18 等任何非阶梯值。

### 4.4 圆角

| Token | px | 用途 |
|---|---|---|
| `radius-sm` | 4 | 标签、徽章、小按钮 |
| `radius-md` | 6 | 按钮、输入框、dropdown（**默认控件**） |
| `radius-lg` | 8 | 卡片、面板、模态框 |
| `radius-xl` | 12 | 大型容器、对话框 |
| `radius-full` | 9999 | 头像、状态点 |

### 4.5 阴影（三层）

```css
--shadow-rest:   0 1px 2px 0 rgb(0 0 0 / 0.04);
--shadow-raised: 0 2px 4px -1px rgb(0 0 0 / 0.06),
                 0 4px 8px -2px rgb(0 0 0 / 0.05);
--shadow-overlay: 0 4px 12px -2px rgb(0 0 0 / 0.08),
                  0 12px 32px -8px rgb(0 0 0 / 0.12);
```

- `rest`：默认卡片、面板
- `raised`：hover 提升、悬浮按钮
- `overlay`：dropdown、popover、modal、drawer

**禁止**任何自定义阴影值。

### 4.6 深色模式预留

所有颜色通过 CSS 变量定义，形如：

```css
:root {
  --tianji-bg-canvas: var(--tianji-gray-1);
  --tianji-text-primary: var(--tianji-gray-9);
  /* ... */
}

[data-theme='dark'] {
  --tianji-gray-1: #0A0A0B;
  --tianji-gray-9: #F4F4F5;
  /* ... 完整映射在深色实施时定义 ... */
}
```

深色实施时遵循以下规则（本次不实现，仅约束架构）：

- 中性色阶**完全反转**（light 的 1 ↔ dark 的 12）
- 主色 / 语义色**保 hue 调亮**（light `#5E6AD2` → dark `#7C85E0`）
- 阴影**全部去掉**，改用 1px 边框 + 表面亮度差表达层级
- antd 侧通过 `theme.darkAlgorithm` + 同一组种子 token 自动生成

## 5. 布局规格

```
┌────────────────────────────────────────────────────────────────┐
│ TopBar (64px, sticky)                                          │
├──────────┬─────────────────────────────────────────────────────┤
│          │                                                     │
│  Side    │   Content (max-width: 1200px, padding: 32px)      │
│  Nav     │                                                     │
│  240px   │                                                     │
│  (64px   │                                                     │
│  collap) │                                                     │
│          │                                                     │
└──────────┴─────────────────────────────────────────────────────┘
```

| 区域 | 尺寸 | 说明 |
|---|---|---|
| TopBar | 高度 64px，z-index 30，sticky | 品牌名 + 当前页面标题 + 状态徽章 + 操作区 |
| SideNav | 展开 240px，折叠 64px | 一级导航（图标 + 标签），底部收纳设置/折叠按钮 |
| Content | 最大宽 1200px，居中，水平 padding 32px | 取代当前的 760px |
| Gutter | 24px（卡片之间） | |

**关键变化**：
- 侧边栏从 224px → 240px（更透气）
- 顶栏从 56px → 64px（与主流 SaaS 对齐）
- 内容最大宽从 760px → 1200px（适配宽屏）
- 折叠态从 80px → 64px（更紧凑）

## 6. 组件策略

### 6.1 直接使用 antd + token 覆写

通过 `ConfigProvider.theme` 配置即可达标，**不写自定义 CSS**：

- Button / Input / Select / DatePicker / Form
- Table / Pagination / Tabs
- Modal / Drawer / Popover / Tooltip
- Alert / Message / Notification
- Tag / Badge / Avatar
- Menu（仅作为 SideNav 内部使用）

### 6.2 保留语义但视觉重做

以下自定义组件保留 React 结构与逻辑，**视觉层全部重写**（去掉金属感、虚线、发光动画，改为扁平 + 微阴影 + 精确排版）：

| 现有组件 | 重做要点 |
|---|---|
| `RunDeck` | 去掉 trace tape 虚线、throb 闪烁，改为水平步骤条 + 微动效 |
| `MessageTimeline` | 用户气泡保留深色反色；agent 消息去掉左侧 signal 边条，改用更大的留白与头像区分 |
| `OperationSlip` | 去掉金属渐变 rail，改为左侧 2px 实色竖条（accent 色）+ 普通卡片 |
| `ApprovalGate` | 去掉琥珀渐变 + 大写等宽字标题，改为警示色左边框 + 标准卡片 |
| `RunContextRail` | 去掉等宽字体大数字，改为标准键值对 + 少量 mono |
| `MessageComposer` | 保留聚焦态边框色变化，去掉发光 ring |

### 6.3 删除的装饰元素

以下元素全部移除，不保留：

- `tj-beam` 脉冲绿点动画（顶栏的"API ready"光圈）
- `tj-throb` 等待中的呼吸动画
- `tj-blink` 闪烁光标
- `TianjiMark` 北斗七星 SVG logo **整体删除**（包括星轨连线与七个圆点）。品牌位改用纯文字「天机 / Tianji」（`text-md` medium + `gray-11` 色），不保留任何图形标记
- 所有等宽字体大写 + 字母间距拉开（`letter-spacing: 0.12em` 等）的"标签"——改为 `text-xs` regular、灰色、正常大小写与字距
- 所有 `999px` 圆角 chip（改用 `radius-sm`/`md` 的方圆形标签）

### 6.4 新增

| 组件 | 说明 |
|---|---|
| `PageHeader` | 页面标题 + 副标题 + 主操作按钮，统一替代各页面顶部散落的 Flex 布局 |
| `EmptyState` | 标准化空状态（图标 + 标题 + 描述 + 主操作），替代 `tj-empty` |
| `StatusBadge` | 标准化状态徽章（成功/警告/错误/信息/中性，五种），替代所有 `tj-stat-*` |
| `KeyValueList` | 标准化键值对展示，替代 `tj-kv` |

## 7. 关键页面重设计要点

### 7.1 Workspace（最重要页面）

- **顶栏**：左 = 「天机 / Tianji」文字 logo（`text-md` medium）；右 = 连接状态点（静态，无动画）+ 语言切换
- **主区**：
  - `PageHeader`：标题「工作台」+ 副标题「与 Agent 协作完成任务」
  - `RunDeck`：当前 run 的状态卡片，宽度 100%
  - `MessageTimeline`：消息流，宽度 100%
  - `MessageComposer`：底部固定
- **右侧** `RunContextRail`：固定 280px 宽，仅在 ≥ 1280px 视口显示
- **删除**：所有「mission log」装饰文字（RUN ID、TRACE、PHASE 等大写等宽字标签）

### 7.2 Sessions / Operations / Incidents / Approvals

- 统一使用 `PageHeader` + `Table` 或 `Card` 列表
- 不再各自造顶部布局
- 状态一律使用 `StatusBadge`

### 7.3 Admin

- 标签页 + 卡片组合
- 危险操作（删除 / 禁用）使用 `error` 色按钮 + 二次确认 Modal

## 8. 实施分阶段

按依赖关系排序，每个阶段独立可发布。

| 阶段 | 内容 | 工作量估算 |
|---|---|---|
| **P0** | Token 系统落地：重写 `tokens.ts` + `theme.ts` + `workbench.css` 变量定义；引入 Inter / JetBrains Mono 字体 | 0.5 天 |
| **P1** | 布局壳重做：`AppShell` + `AppHeader` + `PrimaryNavigation`，匹配 §5 规格 | 1 天 |
| **P2** | 通用组件：`PageHeader` / `EmptyState` / `StatusBadge` / `KeyValueList` | 1 天 |
| **P3** | Workspace 页面重做：RunDeck / MessageTimeline / OperationSlip / ApprovalGate / RunContextRail / MessageComposer | 2 天 |
| **P4** | 其余页面（Sessions / Operations / Approvals / Incidents / Admin）适配新 token 与新组件 | 1 天 |
| **P5** | 清理：删除 `workbench.css` 中遗留的 `tj-*` 类；删除未使用的 token；删除动画关键帧 | 0.5 天 |

**总计：6 天**（一个前端熟手），符合方案 A 估算。

## 9. 验收标准

实现完成后必须全部满足：

1. 视觉：在任何 1440px 视口下，所有页面通过「Linear/Vercel 同级」的人眼主观评审
2. Token 完备：`workbench.css` 中不再存在任何硬编码 hex / px / font-family，全部走 CSS 变量
3. antd 一致：`ConfigProvider` token 与 CSS 变量同源（同一份 `tokens.ts`）
4. 测试：现有 115 个 vitest 用例全部通过；视觉变化引起的快照更新单独提交
5. 构建：`npm run build` 与 `npm run typecheck` 与 `npm run lint` 全部通过
6. 性能：首屏 CSS 体积 ≤ 现有体积的 80%（删除 856 行自定义 CSS 后应自然满足）

## 10. 风险与开放问题

| 风险 | 缓解 |
|---|---|
| 视觉重做引起大量快照测试失败 | 快照更新与功能修复分两个 commit；只更新视觉快照 |
| Inter 字体加载阻塞首屏 | 使用 `font-display: swap`；字体子集化（仅 latin + latin-ext） |
| 中文 PingFang / Noto Sans SC 在不同 OS 渲染差异 | 接受系统字体差异；不为中文打包字体文件 |
| 用户对蓝紫主色不习惯 | 主色定义集中在 token，后期 1 行可换 |
| 深色模式预留规则未来落地时才发现覆盖不全 | P0 阶段强制要求所有颜色走 CSS 变量，Code Review 拒绝任何硬编码颜色 |

## 11. 显式排除

本次不做：

- 深色模式 UI 实现（仅 token 架构预留）
- 任何路由 / 数据流 / SSE / 审批逻辑改动
- 移动端响应式适配（保持当前桌面优先策略）
- 用户自定义主题
- 国际化字符串新增（仅复用现有 zh-CN / en-US key）
