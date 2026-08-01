"""Bounded, redacted evidence storage with optional encrypted raw retention."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Literal, Protocol, cast
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tianji_ops_agent.domain.models import EvidenceRef
from tianji_ops_agent.evidence.redaction import Redactor

type EvidenceSource = Literal["kubernetes", "prometheus", "loki", "change"]


@dataclass(frozen=True)
class RawRetentionConfig:
    """Administrator-owned reference to one source's encryption key."""

    key_id: str
    key_environment_variable: str

    def __post_init__(self) -> None:
        if not self.key_id.strip():
            raise ValueError("raw retention key ID must not be blank")
        if not self.key_environment_variable.strip():
            raise ValueError("raw retention key environment variable must not be blank")


@dataclass(frozen=True)
class EncryptionMetadata:
    """Non-secret metadata needed by a persistence layer to decrypt ciphertext."""

    key_id: str
    nonce: bytes


@dataclass(frozen=True)
class StoredEvidence:
    """Persistence representation; raw content is either absent or authenticated ciphertext."""

    ref: EvidenceRef
    locator: str
    query: Mapping[str, object]
    excerpt: str
    truncated: bool
    encrypted_raw: bytes | None = None
    encryption: EncryptionMetadata | None = None


@dataclass(frozen=True)
class RedactedEvidence:
    """The only evidence representation intended for Agent-facing consumers."""

    ref: EvidenceRef
    locator: str
    query: Mapping[str, object]
    excerpt: str
    truncated: bool


class EvidenceRepository(Protocol):
    """Small persistence seam implemented by PostgreSQL in a later task."""

    def save(self, record: StoredEvidence) -> None: ...

    def get(self, uri: str) -> StoredEvidence: ...


class InMemoryEvidenceRepository:
    """Deterministic repository for the MVP control plane and unit tests."""

    def __init__(self) -> None:
        self._records: dict[str, StoredEvidence] = {}

    def save(self, record: StoredEvidence) -> None:
        if record.ref.uri in self._records:
            raise ValueError("evidence URI already exists")
        self._records[record.ref.uri] = record

    def get(self, uri: str) -> StoredEvidence:
        try:
            return self._records[uri]
        except KeyError as exc:
            raise KeyError(f"unknown evidence URI: {uri}") from exc

    def uris(self) -> tuple[str, ...]:
        return tuple(sorted(self._records))


class EvidenceStore:
    """Create stable evidence references while keeping model context safe and bounded."""

    def __init__(
        self,
        repository: EvidenceRepository,
        redactor: Redactor,
        *,
        max_excerpt_bytes: int = 16_384,
        redaction_version: str = "redactor-v1",
        raw_retention: Mapping[EvidenceSource, RawRetentionConfig] | None = None,
    ) -> None:
        if max_excerpt_bytes <= 0:
            raise ValueError("maximum evidence excerpt size must be positive")
        if not redaction_version.strip():
            raise ValueError("redaction version must not be blank")
        self._repository = repository
        self._redactor = redactor
        self._max_excerpt_bytes = max_excerpt_bytes
        self._redaction_version = redaction_version
        self._raw_retention = dict(raw_retention or {})

    def put(
        self,
        *,
        source: EvidenceSource,
        content: object,
        locator: str,
        query: Mapping[str, object] | None = None,
        captured_at: datetime | None = None,
    ) -> EvidenceRef:
        """Persist metadata and a bounded redacted excerpt, returning its stable reference."""
        raw = _content_bytes(content)
        uri = f"evidence://{source}/{uuid4()}"
        redacted = self._redactor.redact(_redaction_input(content, raw)).text
        excerpt, truncated = _truncate_utf8(redacted, self._max_excerpt_bytes)
        ref = EvidenceRef(
            uri=uri,
            source=source,
            captured_at=captured_at or datetime.now(UTC),
            content_sha256=hashlib.sha256(raw).hexdigest(),
            redaction_version=self._redaction_version,
        )
        safe_locator = cast(str, json.loads(self._redactor.redact(locator).text))
        safe_query = _redacted_mapping(self._redactor, query or {})
        encrypted_raw, encryption = self._encrypt_raw(source, uri, raw)
        self._repository.save(
            StoredEvidence(
                ref=ref,
                locator=safe_locator,
                query=safe_query,
                excerpt=excerpt,
                truncated=truncated,
                encrypted_raw=encrypted_raw,
                encryption=encryption,
            )
        )
        return ref

    def read_redacted(self, evidence: EvidenceRef | str) -> RedactedEvidence:
        """Read the Agent-safe evidence view without exposing ciphertext or raw content."""
        uri = evidence.uri if isinstance(evidence, EvidenceRef) else evidence
        record = self._repository.get(uri)
        return RedactedEvidence(
            ref=record.ref,
            locator=record.locator,
            query=record.query,
            excerpt=record.excerpt,
            truncated=record.truncated,
        )

    def redact_for_agent(self, value: object) -> object:
        """Return a JSON-safe redacted value for bounded tool result construction."""
        return json.loads(self._redactor.redact(value).text)

    def _encrypt_raw(
        self,
        source: EvidenceSource,
        uri: str,
        raw: bytes,
    ) -> tuple[bytes | None, EncryptionMetadata | None]:
        config = self._raw_retention.get(source)
        if config is None:
            return None, None
        key = _load_aes_256_key(config.key_environment_variable)
        nonce = os.urandom(12)
        ciphertext = AESGCM(key).encrypt(nonce, raw, uri.encode("utf-8"))
        return ciphertext, EncryptionMetadata(key_id=config.key_id, nonce=nonce)


def _content_bytes(content: object) -> bytes:
    if isinstance(content, bytes):
        return content
    if isinstance(content, bytearray):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    try:
        serialized = json.dumps(
            content,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError):
        serialized = str(content)
    return serialized.encode("utf-8")


def _redaction_input(content: object, raw: bytes) -> object:
    if not isinstance(content, bytes | bytearray):
        return content
    decoded = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(decoded)
    except json.JSONDecodeError:
        return decoded


def _redacted_mapping(redactor: Redactor, value: Mapping[str, object]) -> Mapping[str, object]:
    parsed = json.loads(redactor.redact(value).text)
    if not isinstance(parsed, dict):
        raise TypeError("redacted evidence query must remain an object")
    return MappingProxyType(cast(dict[str, object], parsed))


def _truncate_utf8(value: str, limit: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value, False
    return encoded[:limit].decode("utf-8", errors="ignore"), True


def _load_aes_256_key(environment_variable: str) -> bytes:
    encoded = os.environ.get(environment_variable)
    if encoded is None:
        raise ValueError("raw retention encryption key is not configured")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("raw retention encryption key must be valid base64") from exc
    if len(key) != 32:
        raise ValueError("raw retention encryption key must decode to exactly 32 bytes")
    return key
