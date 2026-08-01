"""Shared helpers for bounded Agent-facing adapter values."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.evidence.bounds import bound_key, bound_text

MIN_TOOL_RESULT_BYTES = 640


def bound_strings(value: object, *, max_bytes: int) -> tuple[object, bool]:
    """Recursively bound strings without splitting UTF-8 code points."""
    if max_bytes <= 0:
        raise ValueError("maximum string size must be positive")
    if isinstance(value, str):
        return bound_text(value, max_bytes=max_bytes)
    if isinstance(value, Mapping):
        bounded: dict[str, object] = {}
        truncated = False
        for key, item in value.items():
            safe_key, key_truncated = bound_key(str(key), max_bytes=max_bytes)
            safe_item, item_truncated = bound_strings(item, max_bytes=max_bytes)
            bounded[safe_key] = safe_item
            truncated = truncated or key_truncated or item_truncated
        return bounded, truncated
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        bounded_items: list[object] = []
        truncated = False
        for item in value:
            safe_item, item_truncated = bound_strings(item, max_bytes=max_bytes)
            bounded_items.append(safe_item)
            truncated = truncated or item_truncated
        return bounded_items, truncated
    return value, False


def tool_result_json_size(result: ToolResult) -> int:
    """Measure the exact Pydantic JSON representation sent across the Agent boundary."""
    return len(result.model_dump_json().encode("utf-8"))


def result_too_large_failure(*, error_code: str, max_bytes: int) -> ToolResult:
    """Return the bounded terminal failure used when a success envelope cannot fit."""
    result = ToolResult.failed(
        error_code=error_code,
        retryable=False,
        summary="Tool result exceeded the configured size limit.",
    )
    if tool_result_json_size(result) > max_bytes:
        raise ValueError("configured result limit cannot fit failure envelope")
    return result
