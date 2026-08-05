"""Central bilingual message catalog keyed by symbolic or literal message key.

Every entry is keyed by a stable identifier (``errors.operation_not_found``) or,
for validator messages, by the exact English source string. ``tr`` falls back
from the requested locale to en-US, then to the generic en entry, then to the
key itself, so untranslated entries degrade to English without raising.
"""

from __future__ import annotations

from collections.abc import Mapping

CATALOG: dict[str, Mapping[str, str]] = {
    # --- errors.* ---
    "errors.operation_not_found": {"en": "Operation not found", "zh-CN": "操作不存在"},
    "errors.conversation_not_found": {"en": "Conversation not found", "zh-CN": "会话不存在"},
    "errors.run_not_found": {"en": "Run not found", "zh-CN": "运行不存在"},
    "errors.forbidden": {"en": "Forbidden", "zh-CN": "无权限"},
    "errors.unauthorized": {"en": "Unauthorized", "zh-CN": "未授权"},
    "errors.authentication_unavailable": {
        "en": "Authentication unavailable",
        "zh-CN": "认证服务不可用",
    },
    "errors.chat_service_unavailable": {"en": "Chat service unavailable", "zh-CN": "聊天服务不可用"},
    "errors.approval_service_unavailable": {"en": "Approval service unavailable", "zh-CN": "审批服务不可用"},
    "errors.approval_unavailable": {"en": "Approval unavailable", "zh-CN": "审批不可用"},
    "errors.approval_not_found": {"en": "Approval not found", "zh-CN": "审批不存在"},
    "errors.approval_expired": {"en": "Approval expired", "zh-CN": "审批已过期"},
    "errors.approval_conflict": {"en": "Approval conflict", "zh-CN": "审批状态冲突"},
    "errors.invalid_approval_decision": {"en": "Invalid approval decision", "zh-CN": "无效的审批决定"},
    "errors.admin_service_unavailable": {"en": "Admin service unavailable", "zh-CN": "管理服务不可用"},
    "errors.skill_admin_unavailable": {
        "en": "Skill administration unavailable",
        "zh-CN": "Skill 管理服务不可用",
    },
    "errors.alert_ingestion_unavailable": {
        "en": "Alert ingestion unavailable",
        "zh-CN": "告警接入服务不可用",
    },
    "errors.invalid_alert_payload": {"en": "Invalid alert payload", "zh-CN": "无效的告警负载"},
    "errors.organization_not_found": {"en": "Organization not found", "zh-CN": "组织不存在"},
    "errors.invalid_last_event_id": {"en": "Invalid Last-Event-ID", "zh-CN": "无效的 Last-Event-ID"},
    "errors.invalid_request_body": {"en": "Invalid request body", "zh-CN": "无效的请求体"},
    "errors.request_body_too_large": {"en": "Request body too large", "zh-CN": "请求体过大"},
    "errors.malformed_json_body": {"en": "Malformed JSON body", "zh-CN": "请求体 JSON 格式错误"},
    "errors.internal_server_error": {"en": "Internal server error", "zh-CN": "服务器内部错误"},
    "errors.invalid_content_length": {"en": "Invalid Content-Length", "zh-CN": "无效的 Content-Length"},
    "errors.skill_archive_too_large": {"en": "Skill archive exceeds 2 MiB", "zh-CN": "Skill 压缩包超过 2 MiB"},
    "errors.only_en_key": {"en": "Only English"},
    # --- skills.*（B4 会复用此插值 key） ---
    "skills.unknown_version_named": {
        "en": "unknown Skill version: {name}",
        "zh-CN": "未知的 Skill 版本：{name}",
    },
    # --- skills.*（续） ---
    "skills.assignment_org_mismatch": {"en": "assignment organization does not match requested organization", "zh-CN": "分配的组织与请求的组织不匹配"},
    "skills.assignment_unknown_version": {"en": "assignment references unknown installed Skill version", "zh-CN": "分配引用了未知的 Skill 版本"},
    "skills.upgrade_name_mismatch": {"en": "upgrade path Skill name does not match archive", "zh-CN": "升级路径的 Skill 名称与压缩包不匹配"},
    "skills.unsafe_destination": {"en": "unsafe install destination", "zh-CN": "不安全的安装目录"},
    "skills.name_mismatch": {"en": "Skill name must match its top-level directory", "zh-CN": "Skill 名称必须与其顶层目录一致"},
    "skills.unregistered_tools": {"en": "Skill references unregistered tools: {tools}", "zh-CN": "Skill 引用了未注册的工具：{tools}"},
    "skills.unsafe_identifier": {"en": "unsafe {kind} identifier", "zh-CN": "不安全的 {kind} 标识符"},
    # --- incidents.* ---
    "incidents.org_identity_required": {"en": "organization identity is required", "zh-CN": "必须提供组织身份"},
    "incidents.webhook_version": {"en": "Alertmanager webhook version must be 4", "zh-CN": "Alertmanager webhook 版本必须为 4"},
    "incidents.batch_status_invalid": {"en": "Alertmanager batch status is invalid", "zh-CN": "Alertmanager 批次状态无效"},
    "incidents.notification_reason_type": {"en": "Alertmanager notification_reason must be a string", "zh-CN": "Alertmanager notification_reason 必须是字符串"},
    "incidents.alerts_array_required": {"en": "alerts must be an array", "zh-CN": "alerts 必须是数组"},
    "incidents.alerts_not_empty": {"en": "alerts must not be empty", "zh-CN": "alerts 不能为空"},
    "incidents.batch_too_large": {"en": "alert batch exceeds the alert limit", "zh-CN": "告警批次超过告警上限"},
    "incidents.alert_object_required": {"en": "alert {index} must be an object", "zh-CN": "第 {index} 条告警必须是对象"},
    "incidents.alert_status_invalid": {"en": "alert {index} status is invalid", "zh-CN": "第 {index} 条告警状态无效"},
    "incidents.alert_unknown_cluster": {"en": "alert {index} references an unknown cluster", "zh-CN": "第 {index} 条告警引用了未知集群"},
    "incidents.no_matching_incident": {"en": "resolved alert has no matching incident", "zh-CN": "已恢复的告警没有匹配的事件"},
    "incidents.labels_object_required": {"en": "alert {index} labels must be an object", "zh-CN": "第 {index} 条告警的 labels 必须是对象"},
    "incidents.labels_too_many": {"en": "alert {index} has too many labels", "zh-CN": "第 {index} 条告警的 labels 过多"},
    "incidents.labels_string_values": {"en": "alert {index} labels must contain strings", "zh-CN": "第 {index} 条告警的 labels 必须是字符串"},
    "incidents.label_key_blank": {"en": "alert {index} label keys must not be blank", "zh-CN": "第 {index} 条告警的 label 键不能为空"},
    "incidents.label_key_too_large": {"en": "alert {index} label key is too large", "zh-CN": "第 {index} 条告警的 label 键过长"},
    "incidents.label_value_too_large": {"en": "alert {index} label value is too large", "zh-CN": "第 {index} 条告警的 label 值过长"},
    "incidents.label_key_duplicate": {"en": "alert {index} has a duplicate normalized label key", "zh-CN": "第 {index} 条告警存在重复的规范化 label 键"},
    # --- tools.*（工具结果摘要） ---
    "tools.no_connection": {"en": "No authenticated Executor connection is available.", "zh-CN": "没有可用的已认证 Executor 连接。"},
    "tools.scope_mismatch": {"en": "Tool call cluster scope does not match the selected Executor.", "zh-CN": "工具调用的集群范围与所选 Executor 不匹配。"},
    "tools.org_mismatch": {"en": "Tool call organization does not match the Executor binding.", "zh-CN": "工具调用的组织与 Executor 绑定不匹配。"},
    "tools.duplicate_call": {"en": "Duplicate non-idempotent call was rejected.", "zh-CN": "重复的非幂等调用已被拒绝。"},
    "tools.idempotency_key_reused": {"en": "Idempotency key was reused for a different request.", "zh-CN": "幂等键被用于不同的请求。"},
    "tools.idempotent_in_flight": {"en": "Idempotent request is already in flight.", "zh-CN": "幂等请求已在执行中。"},
    "tools.idempotency_record_missing": {"en": "Idempotency record did not contain a reusable result.", "zh-CN": "幂等记录不包含可复用的结果。"},
    "tools.capacity_exhausted": {"en": "Mutation replay protection capacity is temporarily exhausted.", "zh-CN": "变更重放保护容量暂时耗尽。"},
    "tools.protocol_version_mismatch": {"en": "Executor result protocol version did not match the request.", "zh-CN": "Executor 结果协议版本与请求不匹配。"},
    "tools.result_mismatch": {"en": "Executor result did not match the requested call.", "zh-CN": "Executor 结果与请求的调用不匹配。"},
    "tools.deadline_exceeded": {"en": "Executor result arrived after the authorized deadline.", "zh-CN": "Executor 结果在授权截止时间之后到达。"},
    "tools.grant_mismatch": {"en": "Cluster-wide mutation grant did not match the authorized call.", "zh-CN": "集群级变更授权与授权调用不匹配。"},
    "tools.read_incomplete": {"en": "Executor read did not complete before the local request ended.", "zh-CN": "Executor 读取在本地请求结束前未完成。"},
    "tools.executor_disconnected": {"en": "Executor disconnected before a read result arrived.", "zh-CN": "Executor 在读取结果返回前断开连接。"},
    "tools.operation_outcome_unknown": {"en": "Executor operation ended while mutation outcome was unknown.", "zh-CN": "Executor 操作结束时变更结果未知。"},
    "tools.cluster_scope_required": {"en": "A cluster scope is required for this tool.", "zh-CN": "此工具需要集群范围。"},
    "tools.namespace_scope_denied": {"en": "Requested namespace is outside the authorized tool scope.", "zh-CN": "请求的命名空间超出了授权工具范围。"},
    "tools.arguments_mismatch": {"en": "Tool arguments did not match the registered schema.", "zh-CN": "工具参数与注册的模式不匹配。"},
    "tools.unknown_result": {"en": "Tool returned an unrecognized result.", "zh-CN": "工具返回了无法识别的结果。"},
    # --- approvals.* ---
    "approvals.rejected_summary": {"en": "The requested operation was rejected by an authorized approver.", "zh-CN": "该操作已被授权审批人拒绝。"},
    # --- executor.*（Executor 侧工具结果摘要） ---
    "executor.request_deadline_expired": {"en": "Executor request deadline expired.", "zh-CN": "Executor 请求已超过截止时间。"},
    "executor.tool_not_supported": {"en": "Executor tool is not supported.", "zh-CN": "Executor 不支持该工具。"},
    "executor.change_requires_mutation": {"en": "Kubernetes change requires a mutation request.", "zh-CN": "Kubernetes 变更需要 mutation 请求。"},
    "executor.change_phase_invalid": {"en": "Kubernetes change phase must be preview or apply.", "zh-CN": "Kubernetes 变更阶段必须是 preview 或 apply。"},
    "executor.shell_not_configured": {"en": "Restricted shell execution is not configured on this Executor.", "zh-CN": "此 Executor 未配置受限 Shell 执行。"},
    "executor.shell_requires_scope": {"en": "Shell execution requires authorized scope claims.", "zh-CN": "Shell 执行需要授权的范围声明。"},
    "executor.shell_schema_mismatch": {"en": "Shell request did not match the restricted Executor schema.", "zh-CN": "Shell 请求与受限的 Executor 模式不匹配。"},
    # --- validation.*（pydantic 校验器消息，literal key） ---
    "environment must not be blank": {"en": "environment must not be blank", "zh-CN": "环境不能为空"},
    "message must not be blank": {"en": "message must not be blank", "zh-CN": "消息不能为空"},
    "scope values must not be blank": {"en": "scope values must not be blank", "zh-CN": "范围值不能为空"},
    "scope values must be unique": {"en": "scope values must be unique", "zh-CN": "范围值必须唯一"},
}


def translate(key: str, locale: str, **params: object) -> str:
    """Return ``key`` localized to ``locale``, falling back to en-US/en then the key."""
    entry = CATALOG.get(key)
    if entry is None:
        return key
    text = entry.get(locale) or entry.get("en-US") or entry.get("en") or key
    if not params:
        return text
    return text.format_map(_SafeParams(params))


class _SafeParams(dict[str, object]):
    """format_map accessor that leaves unknown placeholders untouched."""

    def __missing__(self, name: str) -> str:
        return "{" + name + "}"
