from datetime import UTC, datetime

import httpx

from tianji_ops_agent.adapters.change_evidence import ChangeEvidenceAdapter
from tianji_ops_agent.adapters.loki import LokiAdapter
from tianji_ops_agent.adapters.prometheus import PrometheusAdapter
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import EvidenceStore, InMemoryEvidenceRepository


def _store() -> EvidenceStore:
    return EvidenceStore(InMemoryEvidenceRepository(), Redactor(), max_excerpt_bytes=512)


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
    assert "rejected-secret" not in result.summary
    assert result.data == {}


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


async def test_change_evidence_returns_generic_failure_for_malformed_fixture() -> None:
    """Would fail if fixture parsing raised through the governed adapter boundary."""
    adapter = ChangeEvidenceAdapter(
        fixtures=[
            {
                "id": "missing-time",
                "cluster": "cluster-a",
                "workload": "payments/api",
            }
        ],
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
