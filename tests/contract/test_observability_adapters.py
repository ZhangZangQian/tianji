import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal

import httpx
import pytest

from tianji_ops_agent.adapters.change_evidence import ChangeEvidenceAdapter
from tianji_ops_agent.adapters.loki import LokiAdapter
from tianji_ops_agent.adapters.prometheus import PrometheusAdapter
from tianji_ops_agent.domain.models import EvidenceRef, ToolResult, thaw_json_value
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import (
    EvidenceStore,
    InMemoryEvidenceRepository,
    RedactedEvidence,
)


def _store() -> EvidenceStore:
    return EvidenceStore(InMemoryEvidenceRepository(), Redactor(), max_excerpt_bytes=512)


class OversizedEnvelopeEvidenceStore(EvidenceStore):
    """Dependency-boundary double that bypasses domain validation like a corrupt repository."""

    def __init__(self) -> None:
        super().__init__(InMemoryEvidenceRepository(), Redactor())
        self._last_ref: EvidenceRef | None = None

    def put(
        self,
        *,
        source: Literal["kubernetes", "prometheus", "loki", "change"],
        content: object,
        locator: str,
        query: Mapping[str, object] | None = None,
        captured_at: datetime | None = None,
    ) -> EvidenceRef:
        del content, locator, query
        self._last_ref = EvidenceRef.model_construct(
            uri=f"evidence://{source}/oversized",
            source=source,
            captured_at=captured_at or datetime.now(UTC),
            content_sha256="0" * 64,
            redaction_version="v" * 10_000,
        )
        return self._last_ref

    def read_redacted(self, evidence: EvidenceRef | str) -> RedactedEvidence:
        del evidence
        assert self._last_ref is not None
        return RedactedEvidence(
            ref=self._last_ref,
            locator="evidence://oversized",
            query={},
            excerpt="",
            truncated=False,
        )


class MaximumEnvelopeEvidenceStore(OversizedEnvelopeEvidenceStore):
    """Store double returning the largest valid canonical evidence envelope."""

    def put(
        self,
        *,
        source: Literal["kubernetes", "prometheus", "loki", "change"],
        content: object,
        locator: str,
        query: Mapping[str, object] | None = None,
        captured_at: datetime | None = None,
    ) -> EvidenceRef:
        del content, locator, query
        uri_prefix = f"evidence://{source}/"
        self._last_ref = EvidenceRef(
            uri=uri_prefix + ("u" * (128 - len(uri_prefix))),
            source=source,
            captured_at=captured_at or datetime.now(UTC),
            content_sha256="0" * 64,
            redaction_version="v" * 64,
        )
        return self._last_ref


async def test_prometheus_adapter_returns_bounded_redacted_result_with_evidence_ref() -> None:
    """Would fail if Prometheus returned unbounded or credential-bearing Agent content."""
    authorization = "Bearer transport-secret"

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == authorization
        series = [
            {
                "metric": {
                    "instance": f"pod-{index}",
                    "authorization": "Bearer payload-secret",
                    "x" * 80: "bounded-key",
                },
                "values": [["1754006400", str(index)]],
            }
            for index in range(101)
        ]
        return httpx.Response(
            200,
            json={"status": "success", "data": {"resultType": "matrix", "result": series}},
        )

    evidence_store = _store()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={"Authorization": authorization},
            timeout=2.0,
            evidence_store=evidence_store,
            max_series=100,
            max_value_bytes=32,
        )
        result = await adapter.query(
            expression="sum(rate(http_requests_total[5m]))",
            start="2026-08-01T00:00:00Z",
            end="2026-08-01T00:10:00Z",
        )

    assert result.status == "success"
    assert len(result.data["series"]) == 100
    assert result.evidence_refs[0].uri.startswith("evidence://prometheus/")
    assert result.warnings == ("truncated",)
    assert "transport-secret" not in result.summary
    assert "payload-secret" not in repr(result.data)
    assert all(
        len(key.encode("utf-8")) <= 32
        for series in result.data["series"]
        for key in series["metric"]
    )
    assert "payload-secret" not in evidence_store.read_redacted(result.evidence_refs[0]).excerpt


async def test_loki_adapter_bounds_total_lines_and_redacts_log_credentials() -> None:
    """Would fail if line limits were per-stream or raw log credentials reached the Agent."""
    authorization = "Bearer loki-transport-secret"

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == authorization
        streams = [
            {
                "stream": {"pod": "api-0"},
                "values": [
                    ["1754006400000000000", "ready"],
                    ["1754006401000000000", "token=log-secret"],
                ],
            },
            {
                "stream": {"pod": "api-1"},
                "values": [["1754006402000000000", "complete"]],
            },
        ]
        return httpx.Response(
            200,
            json={"status": "success", "data": {"resultType": "streams", "result": streams}},
        )

    evidence_store = _store()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={"Authorization": authorization},
            timeout=2.0,
            evidence_store=evidence_store,
            max_lines=2,
        )
        result = await adapter.query(
            expression='{namespace="payments"}',
            start="2026-08-01T00:00:00Z",
            end="2026-08-01T00:10:00Z",
        )

    streams = result.data["streams"]
    assert result.status == "success"
    assert sum(len(stream["values"]) for stream in streams) == 2
    assert result.warnings == ("truncated",)
    assert "loki-transport-secret" not in result.summary
    assert "log-secret" not in repr(result.data)
    assert result.evidence_refs[0].source == "loki"


async def test_http_failure_never_echoes_credentials_or_response_body() -> None:
    """Would fail if exception details or an upstream auth response leaked into ToolResult."""
    secret = "Bearer rejected-secret"

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"authorization failed for {secret}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={"Authorization": secret},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "prometheus_request_failed"
    assert result.retryable is False
    assert "rejected-secret" not in result.summary
    assert result.data == {}


async def test_loki_unauthorized_response_is_not_retryable() -> None:
    """Would fail if an auth/configuration error entered the transient retry loop."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="unauthorized")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={"Authorization": "Bearer rejected-secret"},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="{job=\"api\"}", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "loki_request_failed"
    assert result.retryable is False
    assert "rejected-secret" not in result.summary


@pytest.mark.parametrize("status_code", [429, 503])
async def test_prometheus_transient_http_status_is_retryable(status_code: int) -> None:
    """Would fail if transient rate-limit or server failures were made terminal."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text="temporary failure")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.retryable is True


async def test_loki_transport_failure_is_retryable_without_echoing_exception() -> None:
    """Would fail if transient connection failures became terminal or leaked details."""

    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("credential=transport-secret", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="{job=\"api\"}", start="0", end="1")

    assert result.status == "failed"
    assert result.retryable is True
    assert "transport-secret" not in result.summary


async def test_malformed_prometheus_response_is_not_marked_retryable() -> None:
    """Would fail if a permanent schema error were treated like a transient HTTP failure."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "success", "data": {"result": "invalid"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "prometheus_invalid_response"
    assert result.retryable is False


@pytest.mark.parametrize(
    "member",
    [
        {"metric": "not-a-mapping", "values": [["1", "2"]]},
        {"metric": {"pod": {"nested": "invalid"}}, "values": [["1", "2"]]},
        {"metric": {"pod": "api"}, "values": [["missing-value"]]},
        {"metric": {"pod": "api"}, "values": [{"timestamp": "1", "value": "2"}]},
    ],
)
async def test_prometheus_rejects_malformed_success_members(member: object) -> None:
    """Would fail if malformed members were returned as successful Agent evidence."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "success", "data": {"resultType": "matrix", "result": [member]}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "prometheus_invalid_response"
    assert result.retryable is False


@pytest.mark.parametrize("non_finite", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("position", [0, 1])
async def test_prometheus_rejects_non_finite_sample_scalars(
    non_finite: float,
    position: int,
) -> None:
    """Would fail if NaN or infinity were accepted and serialized as Agent-facing null."""
    sample: list[object] = ["1", "2"]
    sample[position] = non_finite

    def handle(_: httpx.Request) -> httpx.Response:
        payload = {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [{"metric": {"pod": "api"}, "values": [sample]}],
            },
        }
        return httpx.Response(
            200,
            content=json.dumps(payload, allow_nan=True).encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "prometheus_invalid_response"
    assert result.retryable is False
    assert '"series"' not in result.model_dump_json()


@pytest.mark.parametrize(
    "stream",
    [
        {"stream": "not-a-mapping", "values": [["1", "line"]]},
        {"stream": {"pod": {"nested": "invalid"}}, "values": [["1", "line"]]},
        {"stream": {"pod": "api"}, "values": [["missing-line"]]},
        {"stream": {"pod": "api"}, "values": [{"timestamp": "1", "line": "bad"}]},
    ],
)
async def test_loki_rejects_malformed_success_members(stream: object) -> None:
    """Would fail if malformed streams were returned as successful Agent evidence."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "success", "data": {"resultType": "streams", "result": [stream]}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
        )
        result = await adapter.query(expression="{job=\"api\"}", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "loki_invalid_response"
    assert result.retryable is False


async def test_prometheus_bounds_aggregate_samples_labels_and_serialized_bytes() -> None:
    """Would fail if one series bypassed aggregate budgets with 20k samples or labels."""
    samples = [[str(index), str(index)] for index in range(20_000)]
    labels = {f"label-{index}": f"value-{index}" for index in range(1_000)}

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"metric": labels, "values": samples}],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
            max_samples=50,
            max_labels=10,
            max_result_bytes=700,
        )
        result = await adapter.query(expression="up", start="0", end="1")

    data = thaw_json_value(result.data)
    assert isinstance(data, dict)
    series = data["series"]
    assert isinstance(series, list)
    assert sum(len(item["values"]) for item in series) <= 50
    assert sum(len(item["metric"]) for item in series) <= 10
    serialized_result = result.model_dump_json()
    assert len(serialized_result.encode("utf-8")) <= 700
    assert ToolResult.model_validate_json(serialized_result) == result
    assert result.warnings == ("truncated",)


async def test_loki_bounds_aggregate_labels_lines_and_serialized_bytes() -> None:
    """Would fail if many labels or long lines bypassed the final ToolResult byte budget."""
    labels = {f"label-{index}": f"value-{index}" for index in range(1_000)}
    lines = [[str(index), "x" * 1_000] for index in range(1_000)]

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [{"stream": labels, "values": lines}],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=_store(),
            max_lines=20,
            max_labels=5,
            max_result_bytes=1_024,
        )
        result = await adapter.query(expression="{job=\"api\"}", start="0", end="1")

    data = thaw_json_value(result.data)
    assert isinstance(data, dict)
    streams = data["streams"]
    assert isinstance(streams, list)
    assert sum(len(item["values"]) for item in streams) <= 20
    assert sum(len(item["stream"]) for item in streams) <= 5
    assert len(json.dumps(data, separators=(",", ":")).encode("utf-8")) <= 1_024
    assert result.warnings == ("truncated",)


async def test_change_evidence_filters_deterministically_by_scope_and_time() -> None:
    """Would fail if scope filters were ignored or fixture order changed the result."""
    fixtures = [
        {
            "id": "late",
            "cluster": "cluster-a",
            "workload": "payments/api",
            "occurred_at": "2026-08-01T00:08:00Z",
            "summary": "deploy v3",
        },
        {
            "id": "other-cluster",
            "cluster": "cluster-b",
            "workload": "payments/api",
            "occurred_at": "2026-08-01T00:04:00Z",
            "summary": "deploy v9",
        },
        {
            "id": "early",
            "cluster": "cluster-a",
            "workload": "payments/api",
            "occurred_at": "2026-08-01T00:02:00Z",
            "summary": "token=fixture-secret",
        },
        {
            "id": "other-workload",
            "cluster": "cluster-a",
            "workload": "payments/worker",
            "occurred_at": "2026-08-01T00:03:00Z",
            "summary": "deploy worker",
        },
    ]
    adapter = ChangeEvidenceAdapter(fixtures=fixtures, evidence_store=_store())

    result = await adapter.search(
        cluster="cluster-a",
        workload="payments/api",
        start=datetime(2026, 8, 1, 0, 1, tzinfo=UTC),
        end=datetime(2026, 8, 1, 0, 9, tzinfo=UTC),
    )

    changes = result.data["changes"]
    assert [change["id"] for change in changes] == ["early", "late"]
    assert "fixture-secret" not in repr(changes)
    assert result.evidence_refs[0].source == "change"
    assert result.warnings == ()


@pytest.mark.parametrize(
    "fixture",
    [
        {
            "id": "missing-time",
            "cluster": "cluster-a",
            "workload": "payments/api",
        },
        {
            "id": 42,
            "cluster": "cluster-a",
            "workload": "payments/api",
            "occurred_at": "2026-08-01T00:04:00Z",
        },
    ],
)
async def test_change_evidence_returns_generic_failure_for_malformed_fixture(
    fixture: dict[str, object],
) -> None:
    """Would fail if fixture parsing raised through the governed adapter boundary."""
    adapter = ChangeEvidenceAdapter(
        fixtures=[fixture],
        evidence_store=_store(),
    )

    result = await adapter.search(
        cluster="cluster-a",
        workload="payments/api",
        start="2026-08-01T00:00:00Z",
        end="2026-08-01T00:10:00Z",
    )

    assert result.status == "failed"
    assert result.error_code == "change_evidence_invalid_fixture"
    assert result.summary == "Change evidence fixtures are invalid."
    assert result.data == {}


async def test_change_evidence_bounds_nested_items_cardinality_depth_and_bytes() -> None:
    """Would fail if nested fixture structures bypassed aggregate Agent-facing budgets."""
    fixture = {
        "id": "deploy-1",
        "cluster": "cluster-a",
        "workload": "payments/api",
        "occurred_at": "2026-08-01T00:04:00Z",
        "summary": "deploy",
        "large_mapping": {f"key-{index}": f"value-{index}" for index in range(100)},
        "large_list": list(range(100)),
        "deep": {"a": {"b": {"c": {"d": {"e": "too deep"}}}}},
    }
    adapter = ChangeEvidenceAdapter(
        fixtures=[fixture],
        evidence_store=_store(),
        max_nested_items=16,
        max_mapping_items=5,
        max_depth=3,
        max_result_bytes=640,
    )

    result = await adapter.search(
        cluster="cluster-a",
        workload="payments/api",
        start="2026-08-01T00:00:00Z",
        end="2026-08-01T00:10:00Z",
    )

    data = thaw_json_value(result.data)
    assert isinstance(data, dict)
    assert len(result.model_dump_json().encode("utf-8")) <= 640
    assert _max_container_depth(data) <= 5
    assert _max_mapping_size(data) <= 10
    assert _container_item_count(data) <= 32
    assert result.warnings == ("truncated",)


async def test_prometheus_returns_bounded_failure_when_immutable_envelope_cannot_fit() -> None:
    """Would fail if data pruning ended by raising ValueError for an oversized EvidenceRef."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"metric": {}, "values": [["1", "1"]]}],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=OversizedEnvelopeEvidenceStore(),
            max_result_bytes=640,
        )
        result = await adapter.query(expression="up", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "prometheus_result_too_large"
    assert result.retryable is False
    assert len(result.model_dump_json().encode("utf-8")) <= 640


async def test_loki_returns_bounded_failure_when_immutable_envelope_cannot_fit() -> None:
    """Would fail if Loki leaked a fitter exception after all streams were removed."""

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [{"stream": {}, "values": [["1", "line"]]}],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=OversizedEnvelopeEvidenceStore(),
            max_result_bytes=640,
        )
        result = await adapter.query(expression="{job=\"api\"}", start="0", end="1")

    assert result.status == "failed"
    assert result.error_code == "loki_result_too_large"
    assert result.retryable is False
    assert len(result.model_dump_json().encode("utf-8")) <= 640


async def test_change_returns_bounded_failure_when_immutable_envelope_cannot_fit() -> None:
    """Would fail if ChangeEvidence leaked a fitter exception after all items were removed."""
    adapter = ChangeEvidenceAdapter(
        fixtures=[
            {
                "id": "deploy-1",
                "cluster": "cluster-a",
                "workload": "payments/api",
                "occurred_at": "2026-08-01T00:04:00Z",
            }
        ],
        evidence_store=OversizedEnvelopeEvidenceStore(),
        max_result_bytes=640,
    )

    result = await adapter.search(
        cluster="cluster-a",
        workload="payments/api",
        start="2026-08-01T00:00:00Z",
        end="2026-08-01T00:10:00Z",
    )

    assert result.status == "failed"
    assert result.error_code == "change_evidence_result_too_large"
    assert result.retryable is False
    assert len(result.model_dump_json().encode("utf-8")) <= 640


async def test_maximum_valid_evidence_envelope_fits_all_adapter_success_results() -> None:
    """Would fail if the 640-byte minimum did not fit every valid minimal success envelope."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "matrix",
                        "result": [{"metric": {}, "values": [["1", "1"]]}],
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [{"stream": {}, "values": [["1", "line"]]}],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        prometheus_result = await PrometheusAdapter(
            client=client,
            base_url="https://prometheus.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=MaximumEnvelopeEvidenceStore(),
            max_result_bytes=640,
        ).query(expression="up", start="0", end="1")
        loki_result = await LokiAdapter(
            client=client,
            base_url="https://loki.example",
            auth_headers={},
            timeout=2.0,
            evidence_store=MaximumEnvelopeEvidenceStore(),
            max_result_bytes=640,
        ).query(expression="{job=\"api\"}", start="0", end="1")

    change_result = await ChangeEvidenceAdapter(
        fixtures=[
            {
                "id": "deploy-1",
                "cluster": "cluster-a",
                "workload": "payments/api",
                "occurred_at": "2026-08-01T00:04:00Z",
            }
        ],
        evidence_store=MaximumEnvelopeEvidenceStore(),
        max_result_bytes=640,
    ).search(
        cluster="cluster-a",
        workload="payments/api",
        start="2026-08-01T00:00:00Z",
        end="2026-08-01T00:10:00Z",
    )

    for result in (prometheus_result, loki_result, change_result):
        assert result.status == "success"
        assert len(result.model_dump_json().encode("utf-8")) <= 640


def _max_container_depth(value: object, depth: int = 0) -> int:
    if isinstance(value, Mapping):
        return max(
            [depth, *(_max_container_depth(item, depth + 1) for item in value.values())]
        )
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return max([depth, *(_max_container_depth(item, depth + 1) for item in value)])
    return depth


def _max_mapping_size(value: object) -> int:
    if isinstance(value, Mapping):
        return max([len(value), *(_max_mapping_size(item) for item in value.values())])
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return max([0, *(_max_mapping_size(item) for item in value)])
    return 0


def _container_item_count(value: object) -> int:
    if isinstance(value, Mapping):
        return len(value) + sum(_container_item_count(item) for item in value.values())
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return len(value) + sum(_container_item_count(item) for item in value)
    return 0
