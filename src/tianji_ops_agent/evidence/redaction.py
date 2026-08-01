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
_INLINE_CREDENTIAL = re.compile(
    r"(?P<prefix>[\"']?\b(?:api[_-]?key|authorization|token|secret|password|cookie|credential)"
    r"[\"']?\s*[:=]\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;}]+)",
    re.IGNORECASE,
)
_URI_CREDENTIALS = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)(?P<credentials>[^\s/@:]+:[^\s/@]+)@"
)
_JWT_TOKEN = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}\b")
_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{20,255})\b")
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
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

    def _redact_value(self, value: object, path: str, findings: list[RedactionFinding]) -> object:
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

    def _redact_string(self, value: str, path: str, findings: list[RedactionFinding]) -> str:
        structured = _json_container(value)
        if structured is not None:
            redacted = self._redact_value(structured, path, findings)
            return json.dumps(
                redacted,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
        redacted, connection_count = _URI_CREDENTIALS.subn(
            lambda match: f"{match.group('scheme')}{_REDACTED}@", value
        )
        findings.extend(
            RedactionFinding(kind="connection_string", path=path) for _ in range(connection_count)
        )
        redacted, bearer_count = _BEARER_TOKEN.subn(f"Bearer {_REDACTED}", redacted)
        findings.extend(
            RedactionFinding(kind="bearer_token", path=path) for _ in range(bearer_count)
        )
        redacted, inline_count = _INLINE_CREDENTIAL.subn(
            lambda match: f"{match.group('prefix')}{_quoted_redaction(match.group('value'))}",
            redacted,
        )
        findings.extend(
            RedactionFinding(kind="inline_credential", path=path) for _ in range(inline_count)
        )
        redacted, jwt_count = _JWT_TOKEN.subn(_REDACTED, redacted)
        findings.extend(RedactionFinding(kind="jwt_token", path=path) for _ in range(jwt_count))
        redacted, github_count = _GITHUB_TOKEN.subn(_REDACTED, redacted)
        findings.extend(
            RedactionFinding(kind="github_token", path=path) for _ in range(github_count)
        )
        redacted, aws_count = _AWS_ACCESS_KEY.subn(_REDACTED, redacted)
        findings.extend(
            RedactionFinding(kind="aws_access_key", path=path) for _ in range(aws_count)
        )
        return redacted


def _json_container(value: str) -> Mapping[object, object] | list[object] | None:
    stripped = value.strip()
    if not stripped or stripped[0] not in "[{":
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, Mapping | list):
        return parsed
    return None


def _quoted_redaction(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return f"{value[0]}{_REDACTED}{value[-1]}"
    return _REDACTED


def _json_path(parent: str, key: str) -> str:
    if key.isidentifier():
        return f"{parent}.{key}"
    return f"{parent}[{json.dumps(key, ensure_ascii=False)}]"


def sensitive_key_kind(key: str) -> str | None:
    normalized = _KEY_SEGMENT.sub("_", _CAMEL_CASE_BOUNDARY.sub("_", key).lower()).strip("_")
    parts = set(normalized.split("_"))
    if "apikey" in parts or {"api", "key"}.issubset(parts):
        return "api_key"
    for kind in _SENSITIVE_KEY_KINDS:
        if kind in parts:
            return kind
    return None
