from __future__ import annotations

import asyncio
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
    ClusterWideMutationGrant,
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
                completed_at=request.deadline - timedelta(microseconds=1),
                result=ToolResult.succeeded(summary="executor completed"),
            )
        return self.result


class BlockingTransport:
    def __init__(self) -> None:
        self.requests: list[ExecuteRequest] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        self.started.set()
        await self.release.wait()
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at="2026-08-01T00:00:01Z",
            result=ToolResult.succeeded(summary="executor completed"),
        )


class DelayedTransport:
    def __init__(self, delay_seconds: float) -> None:
        self.delay_seconds = delay_seconds
        self.requests: list[ExecuteRequest] = []

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        await asyncio.sleep(self.delay_seconds)
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=request.deadline - timedelta(microseconds=1),
            result=ToolResult.succeeded(summary="executor completed"),
        )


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
    request_timeout: timedelta = timedelta(seconds=30),
    replay_ttl: timedelta = timedelta(hours=24),
    max_replay_entries: int = 10_000,
    max_future_heartbeat_skew: timedelta = timedelta(seconds=30),
) -> ClusterGateway:
    return ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-1"),
        ),
        clock=clock,
        request_timeout=request_timeout,
        read_only_tools=read_only_tools,
        replay_ttl=replay_ttl,
        max_replay_entries=max_replay_entries,
        max_future_heartbeat_skew=max_future_heartbeat_skew,
    )


def test_token_binding_requires_an_explicit_executor_identity() -> None:
    """Would fail if production token bindings could silently fall back to a shared identity."""
    with pytest.raises(TypeError):
        ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a")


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


def test_connection_compares_presented_and_stored_token_digests_constant_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if authentication compared user-controlled identity strings instead of digests."""
    import tianji_ops_agent.adapters.cluster_gateway as cluster_gateway_module

    comparisons: list[tuple[str, str]] = []

    def compare_digest(left: str, right: str) -> bool:
        comparisons.append((left, right))
        return left == right

    monkeypatch.setattr(cluster_gateway_module.hmac, "compare_digest", compare_digest)
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))

    gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())

    assert comparisons
    assert len(comparisons[0][0]) == 64
    assert len(comparisons[0][1]) == 64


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
        (ClusterTokenBinding.from_token("org-1", "cluster-a", "token-b", "executor-1"),)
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


async def test_concurrent_idempotent_duplicate_returns_explicitly_retryable_state() -> None:
    """Would fail if a coalescible concurrent read looked like a terminal operation failure."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    transport = BlockingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call(name="resource_query")
    first_task = asyncio.create_task(gateway.execute("cluster-a", call))
    await transport.started.wait()

    duplicate = await gateway.execute("cluster-a", call)
    transport.release.set()
    first = await first_task

    assert first.status == "success"
    assert duplicate.error_code == "idempotent_call_in_flight"
    assert duplicate.retryable is True
    assert len(transport.requests) == 1


async def test_read_timeout_is_retryable_not_cached_and_can_redispatch_after_reconnect() -> None:
    """Would fail if a timed-out read poisoned its idempotency key or lacked a local timeout."""
    gateway = _gateway(
        FakeClock(datetime(2026, 8, 1, tzinfo=UTC)),
        request_timeout=timedelta(milliseconds=1),
    )
    blocked = BlockingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=blocked)
    call = _call(name="resource_query")

    timed_out = await gateway.execute("cluster-a", call)
    replacement = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=replacement)
    retried = await gateway.execute("cluster-a", call)

    assert timed_out.error_code == "executor_timeout"
    assert timed_out.retryable is True
    assert retried.status == "success"
    assert len(replacement.requests) == 1


async def test_cancelled_mutation_propagates_and_records_unknown_replay_state() -> None:
    """Would fail if cancellation were swallowed or mutation replay state remained unsafe."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    transport = BlockingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call(arguments={"operation": "scale", "idempotency_key": "run-1:call-1"})
    task = asyncio.create_task(gateway.execute("cluster-a", call))
    await transport.started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    duplicate = await gateway.execute("cluster-a", call)

    assert task.cancelled() is True
    assert duplicate.error_code == "mutation_outcome_unknown"
    assert duplicate.retryable is False


async def test_cancelled_read_propagates_and_can_redispatch_afterward() -> None:
    """Would fail if read cancellation poisoned replay state or was converted into a result."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    blocked = BlockingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=blocked)
    call = _call(name="resource_query")
    task = asyncio.create_task(gateway.execute("cluster-a", call))
    await blocked.started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    replacement = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=replacement)
    retried = await gateway.execute("cluster-a", call)

    assert task.cancelled() is True
    assert retried.status == "success"
    assert len(replacement.requests) == 1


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
    connection = gateway.connect(
        _hello(), bearer_token="token-a", transport=RecordingTransport()
    )
    gateway.record_heartbeat(
        ExecutorHeartbeat(
            protocol_version="1",
            organization_id="org-1",
            cluster_id="cluster-a",
            executor_id="executor-1",
            connection_generation=connection.generation,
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
    replacement = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=replacement)
    retried = await gateway.execute("cluster-a", _call(name="resource_query"))

    assert result.status == "failed"
    assert result.error_code == "executor_unavailable"
    assert result.retryable is True
    assert retried.status == "success"
    assert len(replacement.requests) == 1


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
    connection = gateway.connect(
        _hello(), bearer_token="token-a", transport=RecordingTransport()
    )
    heartbeat = ExecutorHeartbeat(
        protocol_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        executor_id="executor-1",
        connection_generation=connection.generation,
        sent_at="2026-08-01T00:00:10Z",
        active_call_ids=("call-1",),
    )

    gateway.record_heartbeat(heartbeat)

    health = gateway.connection_health("cluster-a")
    assert health.last_heartbeat_at == datetime(2026, 8, 1, 0, 0, 10, tzinfo=UTC)
    assert health.active_call_ids == ("call-1",)

    with pytest.raises(ExecutorProtocolError):
        gateway.record_heartbeat(heartbeat.model_copy(update={"executor_id": "stale"}))


def test_stale_same_executor_generation_cannot_disconnect_or_heartbeat_replacement() -> None:
    """Would fail if executor identity alone authorized lifecycle events for a new socket."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    old = gateway.connect(_hello(), bearer_token="token-a", transport=RecordingTransport())
    replacement = gateway.connect(
        _hello(), bearer_token="token-a", transport=RecordingTransport()
    )

    gateway.disconnect(old)

    assert gateway.connection_health("cluster-a").connected is True
    with pytest.raises(ExecutorProtocolError):
        gateway.record_heartbeat(
            ExecutorHeartbeat(
                protocol_version="1",
                organization_id="org-1",
                cluster_id="cluster-a",
                executor_id="executor-1",
                connection_generation=old.generation,
                sent_at="2026-08-01T00:00:01Z",
            )
        )
    gateway.disconnect(replacement)
    assert gateway.connection_health("cluster-a").connected is False


def test_heartbeat_rejects_excessive_future_clock_skew() -> None:
    """Would fail if a future heartbeat could keep a dead Executor healthy indefinitely."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock, max_future_heartbeat_skew=timedelta(seconds=10))
    connection = gateway.connect(
        _hello(), bearer_token="token-a", transport=RecordingTransport()
    )

    with pytest.raises(ExecutorProtocolError):
        gateway.record_heartbeat(
            ExecutorHeartbeat(
                protocol_version="1",
                organization_id="org-1",
                cluster_id="cluster-a",
                executor_id="executor-1",
                connection_generation=connection.generation,
                sent_at="2026-08-01T00:00:11Z",
            )
        )


def test_disconnect_only_removes_the_matching_executor_session() -> None:
    """Would fail if a stale disconnect event could tear down a replacement connection."""
    gateway = _gateway(FakeClock(datetime(2026, 8, 1, tzinfo=UTC)))
    old = gateway.connect(
        _hello(executor_id="executor-1"),
        bearer_token="token-a",
        transport=RecordingTransport(),
    )
    gateway.connect(
        _hello(executor_id="executor-1"),
        bearer_token="token-a",
        transport=RecordingTransport(),
    )

    gateway.disconnect(old)

    assert gateway.connection_health("cluster-a").connected is True
    assert gateway.connection_health("cluster-a").executor_id == "executor-1"


async def test_replay_cache_ttl_and_capacity_evict_deterministically() -> None:
    """Would fail if replay state retained full results without configured time and size bounds."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock, replay_ttl=timedelta(seconds=10), max_replay_entries=1)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    first = _call(call_id="read-1", name="resource_query")
    second = _call(call_id="read-2", name="resource_query")

    await gateway.execute("cluster-a", first)
    await gateway.execute("cluster-a", first)
    await gateway.execute("cluster-a", second)
    await gateway.execute("cluster-a", first)
    clock.now += timedelta(seconds=11)
    await gateway.execute("cluster-a", first)

    assert [request.call_id for request in transport.requests] == [
        "read-1",
        "read-2",
        "read-1",
        "read-1",
    ]


async def test_read_cache_pressure_does_not_evict_retained_mutation_replay_guard() -> None:
    """Would fail if read-result churn weakened mutation duplicate safety within retention."""
    gateway = _gateway(
        FakeClock(datetime(2026, 8, 1, tzinfo=UTC)),
        max_replay_entries=1,
    )
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    mutation = _call(call_id="mutation-1")

    await gateway.execute("cluster-a", mutation)
    await gateway.execute("cluster-a", _call(call_id="read-1", name="resource_query"))
    duplicate = await gateway.execute("cluster-a", mutation)

    assert duplicate.error_code == "duplicate_non_idempotent_call"
    assert [request.call_id for request in transport.requests] == ["mutation-1", "read-1"]


async def test_capacity_rejects_new_non_idempotent_mutation_without_evicting_guard() -> None:
    """Would fail if a second mutation could displace an unexpired non-idempotent guard."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock, replay_ttl=timedelta(seconds=10), max_replay_entries=1)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    first = _call(call_id="mutation-1")
    second = _call(call_id="mutation-2")

    await gateway.execute("cluster-a", first)
    capacity_failure = await gateway.execute("cluster-a", second)
    first_duplicate = await gateway.execute("cluster-a", first)
    clock.now += timedelta(seconds=11)
    second_after_ttl = await gateway.execute("cluster-a", second)

    assert capacity_failure.error_code == "mutation_replay_capacity_exhausted"
    assert capacity_failure.retryable is True
    assert first_duplicate.error_code == "duplicate_non_idempotent_call"
    assert second_after_ttl.status == "success"
    assert [request.call_id for request in transport.requests] == ["mutation-1", "mutation-2"]


async def test_capacity_rejects_new_idempotent_mutation_without_evicting_cached_result() -> None:
    """Would fail if a second idempotency key displaced an unexpired mutation result guard."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock, replay_ttl=timedelta(seconds=10), max_replay_entries=1)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    first = _call(
        call_id="mutation-1",
        arguments={"idempotency_key": "key-1"},
    )
    second = _call(
        call_id="mutation-2",
        arguments={"idempotency_key": "key-2"},
    )

    first_result = await gateway.execute("cluster-a", first)
    capacity_failure = await gateway.execute("cluster-a", second)
    first_duplicate = await gateway.execute("cluster-a", first)
    clock.now += timedelta(seconds=11)
    second_after_ttl = await gateway.execute("cluster-a", second)

    assert capacity_failure.error_code == "mutation_replay_capacity_exhausted"
    assert capacity_failure.retryable is True
    assert first_duplicate == first_result
    assert second_after_ttl.status == "success"
    assert [request.call_id for request in transport.requests] == ["mutation-1", "mutation-2"]


async def test_cluster_wide_mutation_grant_is_bound_to_policy_scope_and_call() -> None:
    """Would fail if cluster-wide mutation authority could be replayed across calls or clusters."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call()
    grant = ClusterWideMutationGrant(
        grant_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        call_id="call-1",
        policy_rule_id="admin.cluster_wide_change",
        issued_at="2026-08-01T00:00:00Z",
        expires_at="2026-08-01T00:01:00Z",
    )

    result = await gateway.execute(
        "cluster-a",
        call,
        cluster_wide_mutation_grant=grant,
    )

    assert result.status == "success"
    request = transport.requests[0]
    assert request.authorized_scope is not None
    assert request.authorized_scope.cluster_wide_mutation_grant == grant
    mismatched = await gateway.execute(
        "cluster-a",
        _call(call_id="call-2"),
        cluster_wide_mutation_grant=grant,
    )
    assert mismatched.error_code == "invalid_cluster_wide_mutation_grant"


async def test_cluster_wide_grant_expiry_shortens_local_transport_timeout() -> None:
    """Would fail if transport execution could outlive a short-lived policy grant."""
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock, request_timeout=timedelta(milliseconds=100))
    transport = DelayedTransport(0.02)
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = _call(arguments={"idempotency_key": "run-1:call-1"})
    grant = ClusterWideMutationGrant(
        organization_id="org-1",
        cluster_id="cluster-a",
        call_id="call-1",
        policy_rule_id="admin.cluster_wide_change",
        issued_at="2026-08-01T00:00:00Z",
        expires_at="2026-08-01T00:00:00.001Z",
    )

    result = await gateway.execute(
        "cluster-a",
        call,
        cluster_wide_mutation_grant=grant,
    )

    assert result.error_code == "mutation_outcome_unknown"
    assert result.retryable is False


async def test_wildcard_roles_are_filtered_from_executor_authorization() -> None:
    """Would fail if control-plane wildcard claims (cluster:*) reached the executor wire model.

    The executor's ``ExecutorAuthorization.roles`` validator rejects non-canonical
    identifiers such as ``cluster:*``.  These wildcard claims are control-plane
    authorization concepts that the executor never interprets, so the gateway
    must filter them before constructing the wire request.
    """
    clock = FakeClock(datetime(2026, 8, 1, tzinfo=UTC))
    gateway = _gateway(clock)
    transport = RecordingTransport()
    gateway.connect(_hello(), bearer_token="token-a", transport=transport)
    call = ToolCall(
        id="call-1",
        name="resource_query",
        arguments={"kind": "Deployment", "namespace": "payments"},
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset({"admin", "operator", "cluster:*", "environment:*", "namespace:*"}),
        ),
        scope=Scope(
            organization_id="org-1",
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )

    result = await gateway.execute("cluster-a", call)

    assert result.status == "success"
    request = transport.requests[0]
    assert request.authorized_scope is not None
    assert request.authorized_scope.roles == ("admin", "operator")
    assert "*" not in request.model_dump_json()