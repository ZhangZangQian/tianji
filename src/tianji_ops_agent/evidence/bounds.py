"""Deterministic structural and byte bounds for untrusted JSON-like evidence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

_TRUNCATED = "[TRUNCATED]"


@dataclass(frozen=True)
class JsonBounds:
    """Aggregate limits applied while copying one untrusted JSON value."""

    max_total_items: int
    max_mapping_items: int
    max_depth: int
    max_string_bytes: int

    def __post_init__(self) -> None:
        if self.max_total_items <= 0:
            raise ValueError("maximum total JSON items must be positive")
        if self.max_mapping_items <= 0:
            raise ValueError("maximum JSON mapping items must be positive")
        if self.max_depth < 0:
            raise ValueError("maximum JSON depth cannot be negative")
        if self.max_string_bytes <= 0:
            raise ValueError("maximum JSON string size must be positive")


class JsonBounder:
    """Copy JSON-like values while enforcing one shared aggregate item budget."""

    def __init__(self, bounds: JsonBounds) -> None:
        self._bounds = bounds
        self._items_used = 0
        self._truncated = False

    @property
    def truncated(self) -> bool:
        return self._truncated

    def bound(self, value: object, *, depth: int = 0) -> object:
        if isinstance(value, str):
            bounded, truncated = bound_text(value, max_bytes=self._bounds.max_string_bytes)
            self._truncated = self._truncated or truncated
            return bounded
        if isinstance(value, Mapping):
            if depth >= self._bounds.max_depth:
                self._truncated = True
                return self._depth_marker()
            return self._bound_mapping(value, depth)
        if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
            if depth >= self._bounds.max_depth:
                self._truncated = True
                return self._depth_marker()
            return self._bound_sequence(value, depth)
        if isinstance(value, bytes | bytearray):
            bounded, truncated = bound_text(
                bytes(value).decode("utf-8", errors="replace"),
                max_bytes=self._bounds.max_string_bytes,
            )
            self._truncated = self._truncated or truncated
            return bounded
        if value is None or isinstance(value, bool | int | float):
            return value
        bounded, truncated = bound_text(str(value), max_bytes=self._bounds.max_string_bytes)
        self._truncated = self._truncated or truncated
        return bounded

    def _bound_mapping(self, value: Mapping[object, object], depth: int) -> dict[str, object]:
        result: dict[str, object] = {}
        items = sorted(value.items(), key=lambda item: str(item[0]))
        if len(items) > self._bounds.max_mapping_items:
            self._truncated = True
        for key, item in items[: self._bounds.max_mapping_items]:
            if not self._consume_item():
                break
            safe_key, key_truncated = bound_key(
                str(key),
                max_bytes=self._bounds.max_string_bytes,
            )
            self._truncated = self._truncated or key_truncated
            result[safe_key] = self.bound(item, depth=depth + 1)
        return result

    def _bound_sequence(self, value: Sequence[object], depth: int) -> list[object]:
        result: list[object] = []
        for item in value:
            if not self._consume_item():
                break
            result.append(self.bound(item, depth=depth + 1))
        return result

    def _consume_item(self) -> bool:
        if self._items_used >= self._bounds.max_total_items:
            self._truncated = True
            return False
        self._items_used += 1
        return True

    def _depth_marker(self) -> str:
        marker, _ = bound_text(_TRUNCATED, max_bytes=self._bounds.max_string_bytes)
        return marker


def bound_text(value: str, *, max_bytes: int) -> tuple[str, bool]:
    """Bound a string without splitting a UTF-8 code point."""
    if max_bytes <= 0:
        raise ValueError("maximum text size must be positive")
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def bound_key(value: str, *, max_bytes: int) -> tuple[str, bool]:
    """Bound a mapping key while retaining deterministic collision resistance."""
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    digest = hashlib.sha256(encoded).hexdigest()[:8]
    suffix = f"#{digest}"
    if max_bytes <= len(suffix):
        return digest[:max_bytes], True
    prefix = encoded[: max_bytes - len(suffix)].decode("utf-8", errors="ignore")
    return f"{prefix}{suffix}", True


def serialized_json_size(value: object) -> int:
    """Return deterministic compact UTF-8 JSON size."""
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )


def fit_json_bytes(value: object, *, max_bytes: int) -> tuple[object, bool]:
    """Deterministically shrink a JSON value until its compact encoding fits."""
    if max_bytes < 2:
        raise ValueError("maximum serialized JSON size must be at least 2 bytes")
    copied = json.loads(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )
    truncated = False
    while serialized_json_size(copied) > max_bytes:
        copied, changed = _shrink_once(copied)
        if not changed:
            return {}, True
        truncated = True
    return copied, truncated


def _shrink_once(value: object) -> tuple[object, bool]:
    if isinstance(value, dict):
        for key in sorted(value, reverse=True):
            child, changed = _shrink_once(value[key])
            if changed:
                value[key] = child
                return value, True
        if value:
            del value[max(value)]
            return value, True
        return value, False
    if isinstance(value, list):
        for index in range(len(value) - 1, -1, -1):
            child, changed = _shrink_once(value[index])
            if changed:
                value[index] = child
                return value, True
        if value:
            value.pop()
            return value, True
        return value, False
    if isinstance(value, str) and value:
        encoded = value.encode("utf-8")
        target = max(0, len(encoded) // 2)
        return encoded[:target].decode("utf-8", errors="ignore"), True
    return value, False
