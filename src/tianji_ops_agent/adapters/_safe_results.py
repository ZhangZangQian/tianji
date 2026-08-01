"""Shared helpers for bounded Agent-facing adapter values."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence


def bound_strings(value: object, *, max_bytes: int) -> tuple[object, bool]:
    """Recursively bound strings without splitting UTF-8 code points."""
    if max_bytes <= 0:
        raise ValueError("maximum string size must be positive")
    if isinstance(value, str):
        return _bound_text(value, max_bytes=max_bytes)
    if isinstance(value, Mapping):
        bounded: dict[str, object] = {}
        truncated = False
        for key, item in value.items():
            safe_key, key_truncated = _bound_key(str(key), max_bytes=max_bytes)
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


def _bound_text(value: str, *, max_bytes: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def _bound_key(value: str, *, max_bytes: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    digest = hashlib.sha256(encoded).hexdigest()[:8]
    suffix = f"#{digest}"
    suffix_size = len(suffix)
    if max_bytes <= suffix_size:
        return digest[:max_bytes], True
    prefix = encoded[: max_bytes - suffix_size].decode("utf-8", errors="ignore")
    return f"{prefix}{suffix}", True
