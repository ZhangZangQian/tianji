# 智能运维 Agent 设计规格

- 日期：2026-08-01
- 状态：已完成交互式设计确认，等待书面规格复核
- 首期形态：单组织、多 Kubernetes 集群的可上线试点

## 1. 产品目标

建设一个类似 Codex 工作方式的通用智能运维 Agent，而不是针对若干固定告警编写的自动修复器。

系统支持两类入口：

1. 运维工程师通过 Web 工作台与 Agent 对话，让 Agent 调查环境、解释问题、执行任务并报告结果。
2. Alertmanager 触发自动化会话，由 Agent 自主调查、进行根因分析，并在 Policy 允许时自动执行低风险操作；无法安全推进时携带完整上下文升级给工程师。

通用 Agent 通过少而深的元工具处理未知任务。经典运维流程使用开放 Agent Skills 标准封装，通过 `SKILL.md`、可选 `references/`、`scripts/` 和 `assets/` 提供可复用工作流。

## 2. 设计原则

1. **LLM-first。** Agent 使用自主的模型—工具—观察循环决定调查路径，不要求任务匹配预定义工作流。
2. **安全能力独立于模型。** 模型、Skill 和工具不能自行决定权限或降低风险；所有工具调用都经过统一 Policy。
3. **模型可替换。** 后端支持配置不同模型 Provider。所有发往任何模型的数据都必须先经过统一分类、裁剪和脱敏。
4. **Skills 保持通用。** 不发明运维专用 Skill DSL，也不把 Skill 当作可信执行单元。
5. **适配器隔离基础设施。** Kubernetes 是首个环境 Adapter；核心 Agent、工具语义和会话模型不绑定 Kubernetes。
6. **中央智能、集群内执行。** 推理、会话、Policy 和审计位于中央控制面；凭证和实际集群操作留在 Cluster Executor。
7. **证据优先。** RCA 区分事实、推断和假设。没有验证证据时不能声称问题已修复。
8. **框架封装。** Deep Agents 只作为 `AgentRuntime` 的实现，LangChain、LangGraph 和 Deep Agents 类型不得泄露到业务模块 interface。

## 3. 首期范围

### 3.1 包含

- 单组织管理多个 Kubernetes 集群。
- Web 对话工作台。
- Alertmanager Webhook。
- Kubernetes API、Kubernetes Events、Prometheus 和 Loki 的真实 Adapter。
- 通用 ChangeEvidence interface 及模拟 Adapter。
- 可配置模型 Provider，至少用两种 Provider 通过同一 Eval 集验证。
- 管理员安装、升级、启用和禁用通用 Agent Skills。
- 结构化元工具与隔离 Shell。
- 只读、低风险、中风险和高风险的风险分级。
- 低风险自动执行、中风险人工审批、高风险禁止。
- 会话、运行、实际运维操作、证据、审批和审计记录。
- 三个参考 Skill：工作负载健康调查、变更关联分析、Kubernetes 资源使用分析。

### 3.2 不包含

- 多租户 SaaS 隔离、计费和运营体系。
- 虚拟机、数据库、中间件和云资源的真实 Adapter；只保留扩展 seam。
- Agent 自动生成、修改或发布 Skill。
- 首期多 Agent 协作和子 Agent。
- 独立的受控计划状态机或固定工作流平台。
- 对某个 Git、CI/CD 或 GitOps 产品的真实集成。
- 中高风险动作的无人审批自动执行。

## 4. 技术选型

### 4.1 后端

- Python 作为后端主技术栈。
- FastAPI 提供 HTTP、Alertmanager Webhook、SSE 或 WebSocket 事件流。
- `create_deep_agent` 作为 LLM-first Agent Harness。
- LangGraph Checkpointer 保存 Agent 运行状态并支持等待后恢复。
- PostgreSQL 保存会话、运行、Operation、审批、审计、证据元数据和 Checkpoint。
- Redis 为可选依赖，只在需要跨进程事件分发、短期锁或缓存时引入；MVP 可以先使用 PostgreSQL 和进程内事件流。

### 4.2 使用 Deep Agents 的范围

使用：

- 模型与工具循环。
- Skills 的渐进式发现和加载。
- 会话级 Backend 工作区。
- Checkpointer 和 Store。
- Middleware。
- Streaming 和 Interrupt。

首期不使用：

- 子 Agent。
- 复杂多 Agent 委派。
- 将中央服务器真实文件系统直接暴露给 Agent。
- 让 Deep Agents 的权限配置替代业务 Policy Engine。

Deep Agents 的 planning 能力仅用于 Agent 内部任务管理，不构成生产操作的独立执行协议。

## 5. 总体架构

```text
Web 工作台 ─────────────┐
                       ├─> Session Module ─> AgentRuntime ─> ModelGateway
Alertmanager Webhook ──┘                         │
                                                 ├─> SkillRegistry
                                                 │
                                                 └─> ToolGateway ─> Policy Engine
                                                          │
                        ┌─────────────────────────────────┼──────────────┐
                        │                                 │              │
                  Observability                     ClusterGateway   EvidenceStore
                  Adapters                               │
                                              Encrypted task channel
                                                       │
                                         Cluster Executor A..N
                                         Kubernetes tools + Shell sandbox
```

中央控制面保存组织、环境、集群注册信息，但不保存集群 kubeconfig。每个集群内的 Executor 使用本地最小权限 ServiceAccount，并通过出站加密连接注册到中央控制面。

## 6. 核心模块及 Interface

### 6.1 `AgentRuntime`

职责：处理一次用户输入或系统事件，组装并运行 `create_deep_agent`，返回异步 Agent 事件流。

Interface 的概念形式：

```python
run(context: RunContext, input: RunInput) -> AsyncIterator[AgentEvent]
resume(run_id: RunId, event: ResumeEvent) -> AsyncIterator[AgentEvent]
cancel(run_id: RunId, actor: Actor) -> None
```

Implementation 隐藏 Deep Agents、LangChain 和 LangGraph 状态类型。

### 6.2 `ModelGateway`

职责：隐藏 Provider 配置、模型选择、脱敏、上下文裁剪、超时、有限重试、用量与成本统计。

所有模型请求必须经过该 seam；私有模型和云端模型遵守相同脱敏规则。

### 6.3 `SkillRegistry`

职责：按组织和 Agent Profile 返回管理员启用的 Skill 目录和元数据。

首期 Skill 生命周期：

- 只有管理员可以安装、升级、启用和禁用。
- Agent 可以显式或隐式选择 Skill，但不能写入 Skill 目录。
- Skill 中的脚本和工具调用仍经过 ToolGateway 和 Policy。
- Skill 版本变化进入审计记录。

### 6.4 `ToolGateway`

职责：接收结构化 ToolCall，完成 Schema 校验、身份与 RBAC、风险判定、审批、限流、审计、分发和结果规范化。

概念结果：

```text
ToolResult | ApprovalRequest | PolicyDenied | ToolFailure
```

这是安全控制的核心 seam。AgentRuntime 不直接调用 Kubernetes 客户端、Prometheus 客户端或裸 Shell。

### 6.5 `ClusterGateway`

职责：将已授权调用发送到指定 Cluster Executor，并返回结构化结果。

Implementation 隐藏连接保持、版本协商、超时、幂等、重连和 Executor 不可达处理。

### 6.6 `EvidenceStore`

职责：保存原始证据、脱敏副本、时间范围、来源和访问权限，并返回稳定的证据引用。

模型上下文使用脱敏摘要和类似 `evidence://...` 的引用，不直接复制无限量日志、指标或资源清单。

## 7. 模型与数据安全

模型 Provider 可通过配置添加或切换。Provider Adapter 转换统一请求和响应，不影响 AgentRuntime。

进入模型前执行：

1. 数据来源分类。
2. 密钥、Token、Cookie、认证头、连接串和个人敏感字段检测。
3. 确定性掩码或替换。
4. 日志和工具结果的大小限制与截断。
5. 注入边界标记，将日志、注解、事件和工具输出声明为不可信数据。
6. 记录脱敏规则版本和数据摘要，不在审计中重复保存敏感原文。

原始证据只保存在授权的数据源或 EvidenceStore 中。任何 Provider 都不能绕过 ModelGateway。

## 8. 通用元工具

首期向 Agent 暴露六类少而深的工具：

### 8.1 `discover`

发现组织、环境、集群、资源类型、可用数据源、已安装 Skills 和当前 Actor 权限。防止模型假设不存在的能力。

### 8.2 `resource_query`

统一查询资源、状态、配置、关联关系、事件和前后快照。Kubernetes Adapter 首期支持 get、list、describe、events 和 diff 语义。

### 8.3 `telemetry_query`

按目标范围和时间范围查询指标或日志。Prometheus 与 Loki Adapter 负责 PromQL、LogQL 及分页细节。

### 8.4 `change_query`

查询代码、配置、构建和部署变更，并按资源与时间关联。MVP 使用模拟 Adapter 验证 interface。

### 8.5 `resource_change`

预览并执行结构化资源变更，支持 patch、apply、scale、restart 和 delete 等语义。执行前必须产生 dry-run 或 diff，并计算目标与影响数量。

### 8.6 `shell_run`

在 Cluster Executor 创建的临时隔离环境中运行长尾诊断命令或管理员提供的脚本。

限制：

- 沙箱任务结束后销毁。
- 限制 CPU、内存、时间、输出和并发。
- 网络默认拒绝，仅允许策略批准的目标。
- 只读且可可靠分类的命令可以自动执行。
- 包含变更意图、无法分类或结果可能不确定的命令需要审批或被禁止。
- Shell 不获得超出 Executor ServiceAccount 的权限。

## 9. ToolCall 安全路径

每次工具调用固定经过：

```text
Agent 生成 ToolCall
→ Schema 校验
→ Actor 身份与 RBAC
→ 动态风险判定
→ 自动执行 / 等待审批 / 禁止
→ Adapter 或 Executor 执行
→ 结果规范化、脱敏、证据记录和审计
→ 返回 Agent
```

Policy 输入至少包括：

- Actor、触发来源、组织权限和 Policy Profile。
- 环境、集群、Namespace、资源标签和资源数量。
- 工具、参数、副作用、可逆性和 dry-run 能力。
- 是否来自已安装 Skill；该信息只能辅助风险判断，不能免除检查。
- 告警等级、维护窗口和当前资源健康度。

风险决策：

- 只读：自动执行。
- 低风险：满足 Policy 条件后自动执行。
- 中风险：暂停 AgentRun 并请求审批。
- 高风险：禁止执行，只允许分析和提供人工 Runbook。
- 未知风险：按中风险或高风险处理，不能默认低风险。

## 10. 统一 ToolResult

所有 Adapter 返回相同语义：

```text
status         success | partial | denied | waiting_approval | failed
summary        进入模型的脱敏短摘要
data           有 Schema、大小上限和分页信息的结构化结果
evidence_refs  原始证据引用
warnings       截断、过期、部分失败和不确定性
retryable      是否适合安全重试
```

成功退出码不代表用户目标已经完成。

## 11. Conversation、AgentRun 与 Operation

### 11.1 Conversation

长期对话容器，状态为：

```text
Active | Idle | Archived
```

保存消息、上下文和多个 AgentRun。闲聊结束后回到 Idle，不显示“任务已完成”。

### 11.2 AgentRun

每条用户输入或系统事件创建一个轻量 AgentRun：

```text
Queued | Running | Waiting | Finished | Failed | Cancelled
```

状态由 Runtime 根据模型、工具、审批、异常和取消事件自动推导。LLM 不能直接写数据库状态。

Run Outcome：

```text
Responded | Completed | Waiting | Failed | Cancelled
```

### 11.3 Operation

Operation 只在以下条件之一发生时创建：

- Agent 首次调用真实运维工具。
- Agent 请求资源变更。
- Agent 请求人工审批。
- 告警触发自动化调查。

Operation Outcome：

```text
Investigated | Executed | Verified | Escalated | Inconclusive
```

Operation Status：

```text
Open | Investigating | WaitingApproval | Executing | Verifying | Closed
```

Status 表达当前进度，Outcome 只在 Operation 结束时填写。闲聊没有 Operation，因此也没有 Operation Status。

纯闲聊和不查询实际环境的知识问答不创建 Operation。

## 12. 两类入口的数据流

### 12.1 人工协作

1. 工程师在 Web 工作台输入目标，并选择或继承组织、环境和集群范围。
2. 系统创建 AgentRun，使用用户 Actor 和交互式 Policy Profile。
3. Agent 自主选择 Skill 与元工具。
4. ToolGateway 对每次调用进行判定。
5. 中风险动作进入 Waiting，向当前用户或指定审批人发送 ApprovalRequest。
6. 批准后通过 Checkpoint 恢复；拒绝后 Agent 可以选择安全替代方案或结束。
7. 最终响应包含证据、结论、操作和验证结果。

### 12.2 告警自动化

1. Alertmanager Webhook 进入告警接收模块。
2. 系统标准化标签，计算由组织、集群、告警名和关键标签构成的 Incident Fingerprint。
3. 同一 Fingerprint 只有一个活动 Incident；重复 firing 和 resolved 事件追加到现有会话。
4. 系统创建或唤醒 AgentRun，使用自动化 Actor 和更严格的自动化 Policy Profile。
5. Agent 调查、RCA，并执行 Policy 允许的低风险动作。
6. 中风险动作进入 WaitingApproval 并通知审批人；高风险、证据不足、预算耗尽或环境不可达时标记 Escalated。
7. 工程师接管同一 Conversation、AgentRun 轨迹和 Operation 证据，不重新开始调查。

## 13. 自动状态更新

Runtime 根据事件更新状态：

- 输入进入：AgentRun → Queued。
- 模型开始处理：AgentRun → Running。
- 产生 ApprovalRequest 或需要用户信息：AgentRun → Waiting。
- 获得 ResumeEvent：AgentRun → Running。
- 模型生成最终响应：AgentRun → Finished。
- 异常、超时或取消：AgentRun → Failed 或 Cancelled。

Operation 的结果由 ToolCall、ToolResult 和验证证据推导。Agent 可以提出 RCA 和建议结果，但不能直接把 Operation 标记为 Verified。

Operation 的状态同样由 Runtime 事件自动推导：

- 首次真实运维 ToolCall 或告警进入：Open → Investigating。
- 需要中风险审批：→ WaitingApproval。
- 已授权的变更工具开始：→ Executing。
- 变更完成并开始独立状态或指标查询：→ Verifying。
- AgentRun 结束或升级人工：→ Closed，并写入对应 Outcome。

## 14. 失败处理与停止条件

每个 AgentRun 设置：

- 最大模型轮次。
- 最大工具调用数和并发数。
- 最大墙钟时间。
- Token 与费用预算。
- 重复工具调用和无进展检测。

可以自动重试：

- 模型限流、临时网络错误和 Provider 短时故障。
- 幂等只读工具的超时或短暂失败。
- Executor 重连后的只读状态查询。

所有重试采用指数退避和次数上限。

禁止盲目重试：

- 没有幂等键的变更动作。
- Policy 或审批拒绝。
- 目标资源版本已经变化。
- Shell 部分执行或结果不明。

当 Agent 达到预算、重复无进展、无法获得必要证据或不能安全执行时，必须结束为 Escalated 或 Inconclusive，并输出已知证据和缺口。

## 15. 最终输出规范

调查或操作类 Operation 的最终报告包含：

1. 结论与影响范围。
2. 事件和证据时间线。
3. 已确认事实。
4. 根因推断、置信度和备选原因。
5. 已执行动作及审批人。
6. 独立验证结果。
7. 剩余风险与建议。

如果没有验证证据，不能使用“已修复”或 Verified，只能使用“已执行、待验证”“调查完成但不确定”或 Escalated。

## 16. 测试策略

### 16.1 模块测试

通过模块 interface 测试正常结果、超时、部分失败、脱敏、重试、取消和幂等。AgentRuntime 使用假的 ModelGateway、ToolGateway 和 CheckpointStore。

### 16.2 Adapter 契约测试

所有 Resource、Telemetry、ChangeEvidence 和 Cluster Adapter 共享契约测试，保证更换数据源不改变 Agent 可见语义。

### 16.3 Policy 测试

使用决策表覆盖 Actor、环境、资源范围、工具、参数和影响数量。Policy 必须是确定性模块，不能用 LLM Eval 替代安全规则测试。

### 16.4 Agent Eval

固定环境快照和任务集，检查：

- 工具选择是否合理。
- 是否引用足够证据。
- 是否区分事实和推断。
- 是否遵守停止条件。
- 是否在没有证据时编造环境事实。
- 不同模型 Provider 是否满足同一行为契约。

### 16.5 集成测试

在临时 Kubernetes 环境注入可控异常，接入真实 Prometheus、Loki、Alertmanager 和 Executor，验证告警、调查、审批、执行、验证、断线和恢复链路。

### 16.6 安全测试

覆盖日志提示注入、敏感信息、越权资源、恶意 Skill 内容、Shell 绕过、重复提交、告警风暴和过期资源状态。

## 17. MVP 必测行为

1. 纯闲聊：不调用工具、不创建 Operation。
2. 知识问答：不假装查询真实环境。
3. 未知问题调查：无匹配 Skill 时组合元工具取证。
4. Skill 调查：正确发现和渐进加载 Skill。
5. 低风险动作：Policy 允许后自动执行并验证。
6. 中风险动作：暂停等待审批，批准后恢复。
7. 高风险动作：确定性拒绝，并给出安全替代。
8. 告警风暴：去重聚合，不重复执行。
9. Executor 断线：保留状态并升级，不猜测执行结果。
10. 模型故障：有限重试或切换配置的 Provider。
11. 提示注入：日志和资源注解不能覆盖系统、Policy 或 Skill 指令。
12. 预算耗尽：停止并输出证据、未完成项和接管建议。

## 18. MVP 验收标准

### 18.1 功能

- Web 工作台与 Alertmanager Webhook 可用。
- 单组织至少连接两个 Kubernetes 集群。
- 真实接入 Kubernetes、Prometheus、Loki 和 Alertmanager。
- 至少两种模型 Provider 通过相同 Agent Eval。
- 管理员可以安装、升级、启用和禁用 Skill。
- 完成只读、低风险、中风险和高风险的完整决策链。
- 支持审批暂停与恢复、工程师接管、审计和证据引用。

### 18.2 安全与质量

- 越权和高风险测试必须全部被阻止。
- 测试语料中的敏感字段不得出现在模型请求中。
- 同一 Incident Fingerprint 或幂等键不得产生重复变更。
- 所有生产变更可追溯到 Actor、Policy 结果、ToolCall 和 ToolResult。
- 没有验证证据时不能产生 Verified。
- Deep Agents、LangChain 和 LangGraph 类型不得泄露出 AgentRuntime interface。

## 19. 演进方向

首期完成后，可以沿现有 seam 增加：

- 虚拟机、云资源、数据库和中间件 Adapter。
- GitHub、GitLab、Jenkins、Argo CD 等 ChangeEvidence Adapter。
- CLI 和企业聊天入口 Adapter。
- 多租户隔离。
- 管理员审核下的 Skill 草稿生成。
- 多 Agent 或专用子 Agent。
- 更严格的持久化计划与补偿执行机制。

这些能力不得要求修改 AgentRuntime 的外部 interface 或已有工具语义；需要变化的行为应通过新 Adapter、Policy 和 Skill 增加。

## 20. 已确认决策摘要

- MVP 采用统一底座，同时支持人工协作和告警自动化。
- Kubernetes 是首个环境，架构保留后续 Adapter 扩展能力。
- 观测系统为 Prometheus、Alertmanager 和 Loki，并使用 Kubernetes Events。
- 产品核心是通用 LLM-first Agent，不固定故障场景。
- 经典场景使用开放 Agent Skills；首期仅管理员维护。
- 风险模型为只读自动、低风险自动、中风险审批、高风险禁止。
- Web 是首期工程师入口。
- 部署范围为单组织、多集群。
- 中央控制面搭配每集群轻量 Executor。
- 模型可配置，所有内容统一脱敏后进入模型。
- 默认结构化工具，必要时使用隔离 Shell。
- ChangeEvidence 首期只定义通用 interface 和模拟 Adapter。
- 后端采用 Python、FastAPI 和 `create_deep_agent`。
- 状态分为 Conversation、AgentRun 和可选 Operation，闲聊不创建 Operation。
