from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tianji_ops_agent.adapters.cluster_gateway import (
    ClusterGateway,
    ClusterTokenBinding,
    ExecutorAuthenticationError,
    ExecutorProtocolError,
)
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall, ToolResult
from tianji_ops_agent.executor.client import ExecutorDisconnected
from tianji_ops_agent.executor.protocol import (
    ExecuteRequest,
    ExecuteResult,
    ExecutorHeartbeat,
    ExecutorHello,
)


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class RecordingTransport:
    def __init__(self) -> None:
        self.requests: list[ExecuteRequest] = []
        self.result: ExecuteResult | None = None
        self.error: Exception | None = None
        self.after_send: object | None = None

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        if callable(self.after_send):
            self.after_send()
        if self.error is not None:
            raise self.error
        if self.result is None:
            return ExecuteResult(
                protocol_version=request.protocol_version,
                call_id=request.call_id,
                completed_at="2026-08-01T00:00:01Z",
                result=ToolResult.succeeded(summary="executor completed"),
            )
        return self.result


def _hello(
    *,
    protocol_version: str = "1",
    organization_id: str = "org-1",
    cluster_id: str = "cluster-a",
    executor_id: str = "executor-1",
) -> ExecutorHello:
    return ExecutorHello(
        protocol_version=protocol_version,
        organization_id=organization_id,
        cluster_id=cluster_id,
        executor_id=executor_id,
        started_at="2026-08-01T00:00:00Z",
    )


def _call(
    *,
    call_id: str = "call-1",
    name: str = "resource_change",
    arguments: dict[str, object] | None = None,
    organization_id: str = "org-1",
    cluster_id: str = "cluster-a",
) -> ToolCall:
    return ToolCall(
        id=call_id,
        name=name,
        arguments=arguments or {},
        actor=Actor(id="operator-1", organization_id=organization_id),
        scope=Scope(
            organization_id=organization_id,
            environment="prod",
            cluster=cluster_id,
            namespaces=("payments",),
        ),
    )


def _gateway(
    clock: FakeClock,
    *,
    read_only_tools: frozenset[str] = frozenset({"resource_query"}),
) -> ClusterGateway:
    return ClusterGateway(
        token_bindings=(ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a"),),
        clock=clock,
        request_timeout=timedelta(seconds=30),
        read_only_tools=read_only_tools,
    )


def test_connection_authenticates_token_binding_to_claimed_org_and_cluster() -> None:
    """Would fail if a valid token for one cluster could impersonate another binding."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()

    gateway.connect(_hello(), bearer_token="token-a", transport=transport)

    health = gateway.connection_health("cluster-a")
    assert health.connected is True
    assert health.organization_id == "org-1"
    assert health.executor_id == "executor-1"

    with pytest.raises(ExecutorAuthenticationError):
        gateway.connect(_hello(cluster_id="cluster-b"), bearer_token="token-a", transport=transport)
    with pytest.raises(ExecutorAuthenticationError):
        gateway.connect(_hello(organization_id="org-2"), bearer_token="token-a", transport=transport)
    with pytest.raises(ExecutorAuthenticationError):
        gateway.connect(_hello(), bearer_token="wrong-token", transport=transport)


def test_connection_rejects_protocol_version_mismatch() -> None:
    """Would fail if an incompatible Executor could register and receive work."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))

    with pytest.raises(ExecutorProtocolError):
        gateway.connect(
            _hello(protocol_version="2"),
            bearer_token="token-a",
            transport=RecordingTransport(),
        )


def test_rotating_token_bindings_invalidates_old_connection_and_accepts_new_token() -> None:
    """Would fail if bearer-token rotation left an old authenticated session usable."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())

    gateway.replace_token_bindings(
        (ClusterTokenBinding.from_token("org-1", "cluster-a", "token-b"),)
    )

    assert gateway.connection_health("cluster-a").connected is False
    with pytest.raises(ExecutorAuthenticationError):
        gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())
    gateway.connect(_hello(), bearer_token="token-b", transport=RecordingTransport())
    assert gateway.connection_health("cluster-a").connected is True


async def test_execute_sends_credential_free_authorized_scope_and_returns_tool_result() -> None:
    """Would fail if gateway dispatch lost authorization scope or exposed bearer tokens."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)

    result = await gateway.execute(
        "cluster-a",
        _call(
            name="resource_query",
            arguments={"kind": "Pod", "namespace": "payments"},
        ),
    )

    request = transport.requests[0]
    assert result.status == "success"
    assert request.organization_id == "org-1"
    assert request.authorized_scope is not None
    assert request.authorized_scope.namespaces == ("payments",)
    assert request.operation_kind == "read"
    assert request.idempotency_key == "call-1"
    assert "token-a" not in request.model_dump_json()


async def test_duplicate_non_idempotent_call_is_rejected_without_redispatch() -> None:
    """Would fail if reconnect/retry could blindly repeat a non-idempotent mutation."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call(arguments={"operation": "restart"})

    first = await gateway.execute("cluster-a", call)
    duplicate = await gateway.execute("cluster-a", call)

    assert first.status == "success"
    assert duplicate.status == "failed"
    assert duplicate.error_code == "duplicate_non_idempotent_call"
    assert duplicate.retryable is False
    assert len(transport.requests) == 1


async def test_duplicate_idempotent_call_returns_recorded_result_without_redispatch() -> None:
    """Would fail if a repeated idempotency key caused a second cluster operation."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call(arguments={"operation": "scale", "idempotency_key": "run-1:call-1"})

    first = await gateway.execute("cluster-a", call)
    duplicate = await gateway.execute("cluster-a", call)

    assert duplicate == first
    assert len(transport.requests) == 1


async def test_result_with_mismatched_call_id_or_protocol_is_rejected() -> None:
    """Would fail if a delayed result could be attributed to the wrong operation."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    transport.result = ExecuteResult(
        protocol_version="1",
        call_id="other-call",
        completed_at="2026-08-01T00:00:01Z",
        result=ToolResult.succeeded(summary="wrong call"),
    )

    mismatched_call = await gateway.execute("cluster-a", _call())

    assert mismatched_call.error_code == "executor_call_id_mismatch"
    assert mismatched_call.retryable is False

    transport.result = ExecuteResult(
        protocol_version="2",
        call_id="call-2",
        completed_at="2026-08-01T00:00:01Z",
        result=ToolResult.succeeded(summary="wrong protocol"),
    )
    mismatched_protocol = await gateway.execute("cluster-a", _call(call_id="call-2"))
    assert mismatched_protocol.error_code == "executor_protocol_mismatch"


async def test_result_arriving_after_deadline_is_rejected() -> None:
    """Would fail if a stale Executor result could be accepted after its authorization expired."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    transport.after_send = lambda: setattr(clock, "now", clock.now + timedelta(seconds=31))

    result = await gateway.execute("cluster-a", _call())

    assert result.status == "failed"
    assert result.error_code == "executor_deadline_expired"
    assert result.retryable is False


async def test_mutation_disconnect_remains_unknown_and_is_never_inferred_by_heartbeat() -> None:
    """Would fail if transport loss guessed whether an in-flight mutation completed."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    transport.error = ExecutorDisconnected("socket closed")
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)

    result = await gateway.execute("cluster-a", _call())
    gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())
    gateway.record_heartbeat(
        ExecutorHeartbeat(
            protocol_version="1",
            organization_id="org-1",
            cluster_id="cluster-a",
            executor_id="executor-1",
            sent_at="2026-08-01T00:00:05Z",
            active_call_ids=(),
        )
    )

    assert result.status == "failed"
    assert result.error_code == "mutation_outcome_unknown"
    assert result.retryable is False
    assert result.data["outcome"] == "unknown"
    assert gateway.connection_health("cluster-a").last_heartbeat_at == datetime(
        2026, 8, 1, 0, 0, 5, tzinfo=UTC
    )


async def test_read_disconnect_is_retryable_but_not_reported_as_completed() -> None:
    """Would fail if a read-only disconnect were reported as a successful observation."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    transport = RecordingTransport()
    transport.error = ExecutorDisconnected("socket closed")
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)

    result = await gateway.execute("cluster-a", _call(name="resource_query"))

    assert result.status == "failed"
    assert result.error_code == "executor_unavailable"
    assert result.retryable is True


async def test_stale_transport_failure_does_not_disconnect_same_executor_replacement() -> None:
    """Would fail if an old socket close could tear down a newer connection generation."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    stale_transport = RecordingTransport()
    replacement_transport = RecordingTransport()
    stale_transport.error = ExecutorDisconnected("old socket closed")
    stale_transport.after_send = lambda: gateway.connect(
        _hello(),
        bearer_token="token-a",
        transport=replacement_transport,
    )
    gateway.connect(_hello(), bearer_token="token-a", transport=stale_transport)

    result = await gateway.execute("cluster-a", _call())

    assert result.error_code == "mutation_outcome_unknown"
    assert gateway.connection_health("cluster-a").connected is True


def test_heartbeat_requires_current_connection_identity_and_updates_health() -> None:
    """Would fail if a stale or foreign Executor could make a connection appear healthy."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())
    heartbeat = ExecutorHeartbeat(
        protocol_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        executor_id="executor-1",
        sent_at="2026-08-01T00:00:10Z",
        active_call_ids=("call-1",),
    )

    gateway.record_heartbeat(heartbeat)

    health = gateway.connection_health("cluster-a")
    assert health.last_heartbeat_at == datetime(2026, 8, 1, 0, 0, 10, tzinfo=UTC)
    assert health.active_call_ids == ("call-1",)

    with pytest.raises(ExecutorProtocolError):
        gateway.record_heartbeat(heartbeat.model_copy(update={"executor_id": "stale"}))


def test_disconnect_only_removes_the_matching_executor_session() -> None:
    """Would fail if a stale disconnect event could tear down a replacement connection."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    gateway.connect(_hello(executor_id="executor-old"), bearer_token="token-a", transport=RecordingTransport())
    gateway.connect(_hello(executor_id="executor-new"), bearer_token="token-a", transport=RecordingTransport())

    gateway.disconnect("cluster-a", executor_id="executor-old")

    assert gateway.connection_health("cluster-a").connected is True
    assert gateway.connection_health("cluster-a").executor_id == "executor-new"
