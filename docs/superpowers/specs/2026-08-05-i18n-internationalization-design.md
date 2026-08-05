# 国际化（i18n）改造设计

日期：2026-08-05
状态：已评审通过，待实现

## 1. 背景与目标

Tianji 智能运维 Agent 当前所有用户可见文案均为硬编码英文（前端 `web/src` 约 40 个 TSX 组件、150~200 条字符串；后端约 70+ 条 HTTP detail / 服务异常 / 工具结果摘要消息），且存在语言不一致隐患：antd 组件（分页、确认按钮等）因 `ConfigProvider` 未设 `locale` 而默认渲染中文。

目标：中英双语（zh-CN + en-US）国际化改造，覆盖前端 UI、后端全部消息类别与模型侧提示词，修复 antd 语言不一致问题。

## 2. 已确认的需求

- **语言**：zh-CN + en-US 双语
- **范围**：前端 UI 全量 + 后端所有消息类别（HTTP detail / 服务异常 / 工具结果摘要 / 审批消息）+ 系统提示词按语言注入
- **选择机制**：浏览器自动检测 + 手动切换，选择持久化（localStorage），后端按请求头语言返回
- **模型侧**：系统提示词按语言注入；模型生成内容语言由模型决定，不在翻译库内
- **技术方案**：方案 A —— 前端 `react-i18next` + 后端纯 Python 消息目录，不引入 gettext 编译链

## 3. 总体架构与语言流转

```
浏览器自动检测 navigator.language
        │  手动切换（AppHeader 中/EN 切换器）
        ▼
localStorage("tianji.locale") ←—— 持久化，默认值：检测结果，fallback 到 "en-US"
        │
        ▼
   i18next（react-i18next）→ 渲染界面文案 + antd ConfigProvider locale + <html lang>
        │
        ▼
  api-client 每次请求带 Accept-Language: <locale>
        │
        ▼
FastAPI 中间件/依赖解析 → request.state.locale → 路由层 tr() 翻译错误消息
                                              └→ 启动 run 时把 locale 存到 run 记录
                                                   └→ 工具结果摘要 / 审批消息按 run 语言生成
```

关键决策：
- 语言选择权在前端，后端始终从请求头读语言，无独立状态
- 现有英文文案作为源语言（`en-US.json` 即现状文案），新增 `zh-CN.json` 做翻译
- run 级语言持久化：工具结果摘要、审批通知等异步产生的消息需要发起时选择的语言

## 4. 前端设计

### 4.1 依赖

新增 `i18next` + `react-i18next`（最新版支持 React 19；当前项目无任何 i18n 依赖）。

### 4.2 目录结构

```
web/src/shared/i18n/
  index.ts            # i18next 初始化、语言检测、localStorage 读写、<html lang> 同步
  locales/
    en-US.json        # 源语言（现有英文文案 key 化后搬入）
    zh-CN.json        # 中文翻译
web/src/shared/i18n/hooks/useLocale.ts   # 语言切换 hook（读/写/重载）
```

### 4.3 实施要点

1. **初始化**：`initReactI18next`；`lng` 取 localStorage → 否则 `navigator.language`（`zh*`→`zh-CN`，其余→`en-US`）；`fallbackLng: 'en-US'`
2. **antd 语言**：`AppProviders` 的 `ConfigProvider` 加 `locale`（`zh-CN` ↔ `antd/locale/zh_CN`，`en-US` ↔ `antd/locale/en_US`），修复当前 antd 组件渲染中文、应用文案渲染英文的不一致
3. **`<html lang>`**：语言变化时更新 `document.documentElement.lang`
4. **API 头**：`api-client.ts` 的 `apiRequest` 统一携带 `Accept-Language: <当前语言>`（读缓存避免频繁取 DOM）
5. **切换器**：`AppHeader` 添加中/EN 切换控件（antd `Dropdown`/`Segmented`），点击即切换
6. **文案迁移**：150~200 条硬编码字符串逐组件 key 化：`t('key')`；插值用 `t('key', { n })`；含 JSX 的少量用 `<Trans>`；覆盖 `message.success`/toast、`placeholder`、`emptyText`、`aria-label` 等属性型文案
7. **状态兜底文案**：`workspace-reducer.ts` 中 "Run failed" 等兜底文案一并迁移

## 5. 后端设计

### 5.1 新增模块

```
src/tianji_ops_agent/i18n/
  __init__.py      # tr(key, locale, **params) 公开入口
  catalog.py       # 消息目录：{key: {"en": "...", "zh-CN": "..."}}，{param} 插值
  locale.py        # Accept-Language 解析、规范化；FastAPI 依赖 get_locale
```

### 5.2 关键机制

1. **目录组织**：每个 key 一个 `{en, zh-CN}` 条目；中文缺失回退英文（源语言），再回退 key 本身（便于发现漏译）。按业务域分组：`errors.operation_not_found`、`approvals.rejected`、`tools.no_evidence` 等
2. **语言解析**：FastAPI 依赖解析 `Accept-Language`（q 值权重），`zh*`→`zh-CN`、其余→`en-US`，写入 `request.state.locale`，路由层直接取
3. **三类消息落地**：
   - 路由层 `HTTPException`（`routes_*.py` 约 40 处）：`detail=tr("errors.x", locale)`
   - 服务异常（`skills/service.py`、`incidents/service.py` 等）：异常类加**可选 `message_key` + `message_params`** 字段，`__str__` 保留英文供日志；路由捕获后 `tr(exc.message_key, locale, **exc.message_params)` 作为 detail（改动约 15 处）
   - 工具结果摘要 + 审批消息（`adapters/cluster_gateway.py` 等约 30 处）：工具上下文携带 locale，格式化时用 `tr()`，依赖 run 级语言持久化
4. **系统提示词**：`agent/prompts.py` 按语言选择提示词模板（en/zh-CN 两版），run 启动时注入
5. **迁移**：`runs` 表加 `locale VARCHAR(16) NOT NULL DEFAULT 'en-US'`，chat 请求启动 run 时写入

### 5.3 边界原则

服务层不直接依赖请求上下文（保持纯净、可单测）；语言信息只在边界（路由层 / 工具上下文）消费。

## 6. 测试策略

| 层 | 内容 |
|---|---|
| 前端单测 | 现有 Vitest 用例补语言断言；新增 i18n 单测：检测回退、切换持久化、key 完整性（en-US 与 zh-CN key 集合一致） |
| 前端验证 | 构建后手动验证：切语言后 antd 分页/确认按钮与应用文案同步切换 |
| 后端单测 | `tr()` 回退逻辑、Accept-Language 解析（q 值/未知语言/缺失）、异常 message_key 翻译、run locale 持久化 |
| 集成 | 带 Accept-Language 头请求各路由，断言 detail 语言 |

## 7. 实施顺序

1. 后端 i18n 模块 + 语言解析 + 路由/异常翻译 → 后端单测
2. `runs.locale` 迁移 + 工具上下文 locale + 工具/审批摘要翻译 → 提示词注入
3. 前端依赖 + i18n 基础设施 + antd locale 修复 + 切换器
4. 前端 ~200 条文案 key 化迁移（按组件分批）+ 翻译补全
5. 全量验证：构建、测试、双语冒烟

## 8. 明确不做（YAGNI）

- 不引入 ICU 复数/格式化复杂机制（`{n}` 插值足够）
- 不做翻译管理平台 / CI 自动提取（规模小，手工维护 JSON）
- 不强制模型生成内容语言（仅提示词引导）
- 不做用户表 locale 字段 / 多端偏好同步

## 9. 部署注意

- `ExecuteRequest` 新增可选字段 `locale`（默认 "en-US"），用于 Executor 侧结果摘要按 run 语言翻译。
- 该字段随控制面与 Executor 同仓库同批发布生效；`PROTOCOL_VERSION` 未升级（保持 "1"）。
- 混合版本部署（旧 Executor + 新控制面）不受支持：旧 Executor 在 `extra="forbid"` 下会拒绝含 `locale` 的请求。假设控制面与 Executor 始终同批发布。
