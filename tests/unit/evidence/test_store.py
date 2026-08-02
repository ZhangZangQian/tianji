import base64
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import ValidationError

from tianji_ops_agent.domain.models import EvidenceRef, thaw_json_value
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import (
    AsyncEvidenceStore,
    EvidenceStore,
    InMemoryEvidenceRepository,
    RawRetentionConfig,
    StoredEvidence,
)


class _AsyncEvidenceRepository:
    def __init__(self) -> None:
        self.records: dict[str, StoredEvidence] = {}

    async def add(self, record: StoredEvidence) -> None:
        self.records[record.ref.uri] = record

    async def get(self, uri: str) -> StoredEvidence:
        return self.records[uri]


async def test_async_store_releases_transient_staging_after_persistence() -> None:
    """Would fail if async evidence traffic accumulated a duplicate in-memory repository."""
    repository = _AsyncEvidenceRepository()
    store = AsyncEvidenceStore(repository, Redactor())

    evidence_ref = await store.put(
        source="loki",
        content={"message": "bounded"},
        locator="loki://cluster-a/payments",
    )

    assert evidence_ref.uri in repository.records
    with pytest.raises(KeyError):
        store._staging_repository.get(evidence_ref.uri)


def test_store_returns_only_a_bounded_redacted_excerpt_by_default() -> None:
    """Would fail if raw credentials were retained or model-facing evidence were unbounded."""
    repository = InMemoryEvidenceRepository()
    store = EvidenceStore(repository, Redactor(), max_excerpt_bytes=80)
    raw = b'{"authorization":"Bearer raw-secret","message":"' + (b"x" * 160) + b'"}'

    evidence_ref = store.put(
        source="loki",
        content=raw,
        locator="loki://cluster-a/payments",
        query={"logql": '{namespace="payments"}'},
    )
    evidence = store.read_redacted(evidence_ref.uri)
    persisted = repository.get(evidence_ref.uri)

    assert evidence.ref == evidence_ref
    assert evidence.locator == "loki://cluster-a/payments"
    assert evidence.query == {"logql": '{namespace="payments"}'}
    assert len(evidence.excerpt.encode("utf-8")) <= 80
    assert evidence.truncated is True
    assert "raw-secret" not in evidence.excerpt
    assert evidence_ref.content_sha256 == hashlib.sha256(raw).hexdigest()
    assert persisted.encrypted_raw is None
    assert persisted.encryption is None


def test_store_encrypts_optional_raw_retention_with_environment_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if enabled raw retention stored plaintext or used a non-AES-256 key."""
    key = bytes(range(32))
    monkeypatch.setenv("TEST_EVIDENCE_KEY", base64.b64encode(key).decode("ascii"))
    repository = InMemoryEvidenceRepository()
    store = EvidenceStore(
        repository,
        Redactor(),
        raw_retention={
            "prometheus": RawRetentionConfig(
                key_id="pilot-key-1",
                key_environment_variable="TEST_EVIDENCE_KEY",
            )
        },
    )
    raw = b'{"token":"raw-secret","value":42}'

    evidence_ref = store.put(
        source="prometheus",
        content=raw,
        locator="prometheus://primary/api/v1/query_range",
        query={"promql": "up"},
    )
    persisted = repository.get(evidence_ref.uri)

    assert persisted.encrypted_raw is not None
    assert raw not in persisted.encrypted_raw
    assert persisted.encryption is not None
    assert persisted.encryption.key_id == "pilot-key-1"
    assert len(persisted.encryption.nonce) == 12
    assert (
        AESGCM(key).decrypt(
            persisted.encryption.nonce,
            persisted.encrypted_raw,
            evidence_ref.uri.encode("utf-8"),
        )
        == raw
    )
    assert "raw-secret" not in store.read_redacted(evidence_ref.uri).excerpt


def test_store_rejects_missing_or_non_256_bit_retention_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if a retention policy silently weakened encryption or saved partial data."""
    repository = InMemoryEvidenceRepository()
    config = RawRetentionConfig(
        key_id="pilot-key-1",
        key_environment_variable="TEST_EVIDENCE_KEY",
    )
    store = EvidenceStore(
        repository,
        Redactor(),
        raw_retention={"change": config},
    )

    with pytest.raises(ValueError, match="not configured"):
        store.put(source="change", content=b"raw", locator="change://fixture")
    assert repository.uris() == ()

    monkeypatch.setenv("TEST_EVIDENCE_KEY", base64.b64encode(b"short").decode("ascii"))
    with pytest.raises(ValueError, match="32 bytes"):
        store.put(source="change", content=b"raw", locator="change://fixture")
    assert repository.uris() == ()


def test_store_redacts_source_locator_and_query_metadata() -> None:
    """Would fail if credentials leaked through evidence metadata instead of content."""
    store = EvidenceStore(InMemoryEvidenceRepository(), Redactor())

    evidence_ref = store.put(
        source="kubernetes",
        content={"status": "ready"},
        locator="https://user:password@kube.example/api",
        query={"authorization": "Bearer query-secret", "kind": "Pod"},
    )
    evidence = store.read_redacted(evidence_ref)

    assert "password" not in evidence.locator
    assert "query-secret" not in repr(evidence.query)
    assert evidence.query["authorization"] == "[REDACTED]"


def test_store_returns_deeply_immutable_defensive_metadata_snapshots() -> None:
    """Would fail if one reader could mutate nested metadata observed by another reader."""
    repository = InMemoryEvidenceRepository()
    store = EvidenceStore(repository, Redactor())
    query: dict[str, object] = {"filters": [{"namespace": "payments", "token": "original-secret"}]}

    evidence_ref = store.put(
        source="kubernetes",
        content={"status": "ready"},
        locator="kubernetes://cluster-a/pods",
        query=query,
    )
    query["filters"] = [{"token": "injected-after-put"}]
    first = store.read_redacted(evidence_ref)
    second = store.read_redacted(evidence_ref)

    assert first.query is not second.query
    assert "injected-after-put" not in repr(first.query)
    filters = first.query["filters"]
    assert isinstance(filters, Sequence)
    with pytest.raises((AttributeError, TypeError)):
        filters.append({"token": "injected-by-reader"})  # type: ignore[attr-defined]
    assert "injected-by-reader" not in repr(store.read_redacted(evidence_ref).query)


def test_store_bounds_locator_and_nested_query_metadata() -> None:
    """Would fail if metadata bypassed byte, item, mapping-cardinality, or depth bounds."""
    store = EvidenceStore(
        InMemoryEvidenceRepository(),
        Redactor(),
        max_locator_bytes=48,
        max_query_bytes=160,
        max_metadata_items=12,
        max_metadata_mapping_items=4,
        max_metadata_depth=3,
        max_metadata_string_bytes=24,
    )
    query = {
        "authorization": "Bearer metadata-secret",
        "large_mapping": {f"key-{index}": f"value-{index}" for index in range(100)},
        "large_list": list(range(100)),
        "deep": {"a": {"b": {"c": {"d": "too-deep"}}}},
    }

    evidence_ref = store.put(
        source="prometheus",
        content={"status": "success"},
        locator="https://user:password@prometheus.example/" + ("path/" * 100),
        query=query,
    )
    evidence = store.read_redacted(evidence_ref)
    thawed_query = thaw_json_value(evidence.query)

    assert evidence.truncated is True
    assert len(evidence.locator.encode("utf-8")) <= 48
    assert len(json.dumps(thawed_query, separators=(",", ":")).encode("utf-8")) <= 160
    assert _max_container_depth(thawed_query) <= 3
    assert _max_mapping_size(thawed_query) <= 4
    assert _container_item_count(thawed_query) <= 12
    assert "metadata-secret" not in repr(evidence)
    assert "password" not in evidence.locator


def test_evidence_reference_rejects_oversized_immutable_envelope_strings() -> None:
    """Would fail if a valid EvidenceRef could make every bounded ToolResult impossible to fit."""
    base = {
        "source": "prometheus",
        "captured_at": datetime.now(UTC),
        "content_sha256": "0" * 64,
    }

    with pytest.raises(ValidationError):
        EvidenceRef(
            uri="evidence://prometheus/id",
            redaction_version="v" * 65,
            **base,
        )
    with pytest.raises(ValidationError):
        uri_prefix = "evidence://prometheus/"
        EvidenceRef(
            uri=uri_prefix + ("u" * (129 - len(uri_prefix))),
            redaction_version="v1",
            **base,
        )
    with pytest.raises(ValueError, match="redaction version"):
        EvidenceStore(
            InMemoryEvidenceRepository(),
            Redactor(),
            redaction_version="界" * 22,
        )


@pytest.mark.parametrize(
    "unsafe_value",
    [
        "\x00" * 64,
        "\x1f" * 64,
        '"\\' * 32,
        "界" * 21,
    ],
)
def test_evidence_reference_rejects_json_escape_expanding_strings(
    unsafe_value: str,
) -> None:
    """Would fail if raw byte bounds ignored canonical JSON wire expansion."""
    base = {
        "source": "prometheus",
        "captured_at": datetime.now(UTC),
        "content_sha256": "0" * 64,
    }

    with pytest.raises(ValidationError):
        EvidenceRef(
            uri="evidence://prometheus/id",
            redaction_version=unsafe_value,
            **base,
        )
    with pytest.raises(ValidationError):
        EvidenceRef(
            uri=f"evidence://prometheus/{unsafe_value}",
            redaction_version="v1",
            **base,
        )
    with pytest.raises(ValueError, match="redaction version"):
        EvidenceStore(
            InMemoryEvidenceRepository(),
            Redactor(),
            redaction_version=unsafe_value,
        )


def _max_container_depth(value: object, depth: int = 0) -> int:
    if isinstance(value, Mapping):
        return max([depth, *(_max_container_depth(item, depth + 1) for item in value.values())])
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return max([depth, *(_max_container_depth(item, depth + 1) for item in value)])
    return depth


def _max_mapping_size(value: object) -> int:
    if isinstance(value, Mapping):
        return max(
            [
                len(value),
                *(_max_mapping_size(item) for item in value.values()),
            ]
        )
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return max([0, *(_max_mapping_size(item) for item in value)])
    return 0


def _container_item_count(value: object) -> int:
    if isinstance(value, Mapping):
        return len(value) + sum(_container_item_count(item) for item in value.values())
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return len(value) + sum(_container_item_count(item) for item in value)
    return 0
