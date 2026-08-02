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
from typing import Literal, Protocol, cast
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tianji_ops_agent.domain.models import (
    EvidenceRef,
    freeze_json_mapping,
    thaw_json_value,
    validate_redaction_version,
)
from tianji_ops_agent.evidence.bounds import (
    JsonBounder,
    JsonBounds,
    bound_text,
    fit_json_bytes,
)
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


class AsyncEvidenceRepository(Protocol):
    """Non-blocking persistence seam for async application adapters."""

    async def add(self, record: StoredEvidence) -> None: ...

    async def get(self, uri: str) -> StoredEvidence: ...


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

    def remove(self, uri: str) -> None:
        self._records.pop(uri, None)


class EvidenceStore:
    """Create stable evidence references while keeping model context safe and bounded."""

    def __init__(
        self,
        repository: EvidenceRepository,
        redactor: Redactor,
        *,
        max_excerpt_bytes: int = 16_384,
        max_locator_bytes: int = 2_048,
        max_query_bytes: int = 8_192,
        max_metadata_items: int = 256,
        max_metadata_mapping_items: int = 64,
        max_metadata_depth: int = 8,
        max_metadata_string_bytes: int = 1_024,
        redaction_version: str = "redactor-v1",
        raw_retention: Mapping[EvidenceSource, RawRetentionConfig] | None = None,
    ) -> None:
        if max_excerpt_bytes <= 0:
            raise ValueError("maximum evidence excerpt size must be positive")
        validate_redaction_version(redaction_version)
        if max_locator_bytes <= 0:
            raise ValueError("maximum evidence locator size must be positive")
        if max_query_bytes < 2:
            raise ValueError("maximum evidence query size must be at least 2 bytes")
        if max_metadata_depth < 1:
            raise ValueError("maximum evidence metadata depth must be at least one")
        self._repository = repository
        self._redactor = redactor
        self._max_excerpt_bytes = max_excerpt_bytes
        self._max_locator_bytes = max_locator_bytes
        self._max_query_bytes = max_query_bytes
        self._metadata_bounds = JsonBounds(
            max_total_items=max_metadata_items,
            max_mapping_items=max_metadata_mapping_items,
            max_depth=max_metadata_depth,
            max_string_bytes=max_metadata_string_bytes,
        )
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
        redacted_locator = cast(str, json.loads(self._redactor.redact(locator).text))
        safe_locator, locator_truncated = bound_text(
            redacted_locator,
            max_bytes=self._max_locator_bytes,
        )
        safe_query, query_truncated = self._redacted_query(query or {})
        encrypted_raw, encryption = self._encrypt_raw(source, uri, raw)
        self._repository.save(
            StoredEvidence(
                ref=ref,
                locator=safe_locator,
                query=safe_query,
                excerpt=excerpt,
                truncated=truncated or locator_truncated or query_truncated,
                encrypted_raw=encrypted_raw,
                encryption=encryption,
            )
        )
        return ref

    def read_redacted(self, evidence: EvidenceRef | str) -> RedactedEvidence:
        """Read the Agent-safe evidence view without exposing ciphertext or raw content."""
        uri = evidence.uri if isinstance(evidence, EvidenceRef) else evidence
        return _redacted_evidence(self._repository.get(uri))

    def redact_for_agent(self, value: object) -> object:
        """Return a JSON-safe redacted value for bounded tool result construction."""
        return json.loads(self._redactor.redact(value).text)

    def _redacted_query(
        self,
        query: Mapping[str, object],
    ) -> tuple[Mapping[str, object], bool]:
        parsed = json.loads(self._redactor.redact(query).text)
        if not isinstance(parsed, dict):
            raise TypeError("redacted evidence query must remain an object")
        bounder = JsonBounder(self._metadata_bounds)
        bounded = bounder.bound(parsed)
        fitted, byte_truncated = fit_json_bytes(bounded, max_bytes=self._max_query_bytes)
        if not isinstance(fitted, Mapping):
            raise TypeError("bounded evidence query must remain an object")
        return freeze_json_mapping(fitted), bounder.truncated or byte_truncated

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


class AsyncEvidenceStore:
    """Async PostgreSQL-compatible evidence storage with the same safety transforms."""

    def __init__(
        self,
        repository: AsyncEvidenceRepository,
        redactor: Redactor,
        *,
        max_excerpt_bytes: int = 16_384,
        max_locator_bytes: int = 2_048,
        max_query_bytes: int = 8_192,
        max_metadata_items: int = 256,
        max_metadata_mapping_items: int = 64,
        max_metadata_depth: int = 8,
        max_metadata_string_bytes: int = 1_024,
        redaction_version: str = "redactor-v1",
        raw_retention: Mapping[EvidenceSource, RawRetentionConfig] | None = None,
    ) -> None:
        self._repository = repository
        self._staging_repository = InMemoryEvidenceRepository()
        self._builder = EvidenceStore(
            self._staging_repository,
            redactor,
            max_excerpt_bytes=max_excerpt_bytes,
            max_locator_bytes=max_locator_bytes,
            max_query_bytes=max_query_bytes,
            max_metadata_items=max_metadata_items,
            max_metadata_mapping_items=max_metadata_mapping_items,
            max_metadata_depth=max_metadata_depth,
            max_metadata_string_bytes=max_metadata_string_bytes,
            redaction_version=redaction_version,
            raw_retention=raw_retention,
        )

    async def put(
        self,
        *,
        source: EvidenceSource,
        content: object,
        locator: str,
        query: Mapping[str, object] | None = None,
        captured_at: datetime | None = None,
    ) -> EvidenceRef:
        ref = self._builder.put(
            source=source,
            content=content,
            locator=locator,
            query=query,
            captured_at=captured_at,
        )
        record = self._staging_repository.get(ref.uri)
        try:
            await self._repository.add(record)
        finally:
            self._staging_repository.remove(ref.uri)
        return ref

    async def read_redacted(self, evidence: EvidenceRef | str) -> RedactedEvidence:
        uri = evidence.uri if isinstance(evidence, EvidenceRef) else evidence
        return _redacted_evidence(await self._repository.get(uri))

    def redact_for_agent(self, value: object) -> object:
        return self._builder.redact_for_agent(value)


type EvidenceStoreLike = EvidenceStore | AsyncEvidenceStore


async def put_evidence(
    store: EvidenceStoreLike,
    *,
    source: EvidenceSource,
    content: object,
    locator: str,
    query: Mapping[str, object] | None = None,
    captured_at: datetime | None = None,
) -> EvidenceRef:
    if isinstance(store, AsyncEvidenceStore):
        return await store.put(
            source=source,
            content=content,
            locator=locator,
            query=query,
            captured_at=captured_at,
        )
    return store.put(
        source=source,
        content=content,
        locator=locator,
        query=query,
        captured_at=captured_at,
    )


async def read_redacted_evidence(
    store: EvidenceStoreLike, evidence: EvidenceRef | str
) -> RedactedEvidence:
    if isinstance(store, AsyncEvidenceStore):
        return await store.read_redacted(evidence)
    return store.read_redacted(evidence)


def _redacted_evidence(record: StoredEvidence) -> RedactedEvidence:
    query_snapshot = thaw_json_value(record.query)
    if not isinstance(query_snapshot, Mapping):
        raise TypeError("stored evidence query must remain an object")
    return RedactedEvidence(
        ref=record.ref,
        locator=record.locator,
        query=freeze_json_mapping(query_snapshot),
        excerpt=record.excerpt,
        truncated=record.truncated,
    )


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
