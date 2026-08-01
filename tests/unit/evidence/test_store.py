import base64
import hashlib

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import (
    EvidenceStore,
    InMemoryEvidenceRepository,
    RawRetentionConfig,
)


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
