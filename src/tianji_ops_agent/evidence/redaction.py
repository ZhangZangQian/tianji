"""Deterministic removal of sensitive evidence before it reaches a model."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

_REDACTED = "[REDACTED]"
_KEY_SEGMENT = re.compile(r"[^a-z0-9]+")
_CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_BEARER_TOKEN = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_URI_CREDENTIALS = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)(?P<credentials>[^\s/@:]+:[^\s/@]+)@"
)
_SENSITIVE_KEY_KINDS = (
    "authorization",
    "token",
    "secret",
    "password",
    "cookie",
    "credential",
)


@dataclass(frozen=True)
class RedactionFinding:
    """A sensitive-data location, deliberately excluding the original value."""

    kind: str
    path: str


@dataclass(frozen=True)
class RedactedValue:
    """A JSON-safe representation that can be supplied to a model."""

    text: str
    findings: tuple[RedactionFinding, ...]


class Redactor:
    """Redact known credential structures with stable output and findings."""

    def redact(self, value: object) -> RedactedValue:
        findings: list[RedactionFinding] = []
        redacted = self._redact_value(value, "$", findings)
        return RedactedValue(
            text=json.dumps(redacted, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
            findings=tuple(findings),
        )

    def _redact_value(
        self, value: object, path: str, findings: list[RedactionFinding]
    ) -> object:
        if isinstance(value, Mapping):
            return {
                str(key): self._redact_mapping_value(key, item, path, findings)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            }
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            return [
                self._redact_value(item, f"{path}[{index}]", findings)
                for index, item in enumerate(value)
            ]
        if isinstance(value, set | frozenset):
            return [
                self._redact_value(item, f"{path}[{index}]", findings)
                for index, item in enumerate(sorted(value, key=repr))
            ]
        if isinstance(value, bytes | bytearray):
            return self._redact_string(value.decode("utf-8", errors="replace"), path, findings)
        if isinstance(value, str):
            return self._redact_string(value, path, findings)
        if value is None or isinstance(value, bool | int | float):
            return value
        return self._redact_string(str(value), path, findings)

    def _redact_mapping_value(
        self, key: object, value: object, path: str, findings: list[RedactionFinding]
    ) -> object:
        key_text = str(key)
        item_path = _json_path(path, key_text)
        kind = sensitive_key_kind(key_text)
        if kind is not None:
            findings.append(RedactionFinding(kind=kind, path=item_path))
            return _REDACTED
        return self._redact_value(value, item_path, findings)

    def _redact_string(
        self, value: str, path: str, findings: list[RedactionFinding]
    ) -> str:
        redacted, connection_count = _URI_CREDENTIALS.subn(
            lambda match: f"{match.group('scheme')}{_REDACTED}@", value
        )
        findings.extend(
            RedactionFinding(kind="connection_string", path=path)
            for _ in range(connection_count)
        )
        redacted, bearer_count = _BEARER_TOKEN.subn(f"Bearer {_REDACTED}", redacted)
        findings.extend(
            RedactionFinding(kind="bearer_token", path=path) for _ in range(bearer_count)
        )
        return redacted


def _json_path(parent: str, key: str) -> str:
    if key.isidentifier():
        return f"{parent}.{key}"
    return f"{parent}[{json.dumps(key, ensure_ascii=False)}]"


def sensitive_key_kind(key: str) -> str | None:
    normalized = _KEY_SEGMENT.sub("_", _CAMEL_CASE_BOUNDARY.sub("_", key).lower()).strip("_")
    parts = set(normalized.split("_"))
    compact = normalized.replace("_", "")
    if "apikey" in compact:
        return "api_key"
    for kind in _SENSITIVE_KEY_KINDS:
        if kind in parts or kind in compact:
            return kind
    return None
