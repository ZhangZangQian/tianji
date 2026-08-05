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
