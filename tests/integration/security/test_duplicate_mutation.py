from datetime import UTC, datetime

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall, ToolResult
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHello


class _StatefulMutationTransport:
    """Specific external boundary fake whose state exposes duplicate side effects."""

    def __init__(self) -> None:
        self.replicas = 1
        self.side_effects = 0
        self.requests: list[ExecuteRequest] = []

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        self.side_effects += 1
        replicas = request.arguments["replicas"]
        assert isinstance(replicas, int) and not isinstance(replicas, bool)
        self.replicas = replicas
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=datetime(2026, 8, 4, 0, 0, 1, tzinfo=UTC),
            result=ToolResult.succeeded(
                summary="deployment scaled",
                data={"replicas": self.replicas, "resource_version": "rv-2"},
            ),
        )


def _mutation_call(call_id: str) -> ToolCall:
    return ToolCall(
        id=call_id,
        name="resource_change",
        arguments={
            "phase": "apply",
            "operation": "scale",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "checkout-api",
            "replicas": 3,
            "idempotency_key": "approval-execution-42",
        },
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset(
                {"operator", "environment:prod", "cluster:cluster-a", "namespace:payments"}
            ),
        ),
        scope=Scope(
            organization_id="org-1",
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )


async def test_duplicate_mutation_replays_result_without_repeating_side_effect() -> None:
    """Would fail if a retry with one idempotency key executed the mutation twice."""
    now = datetime(2026, 8, 4, 0, 0, tzinfo=UTC)
    gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-a"),
        ),
        clock=lambda: now,
    )
    transport = _StatefulMutationTransport()
    gateway.connect(
        ExecutorHello(
            protocol_version="1",
            organization_id="org-1",
            cluster_id="cluster-a",
            executor_id="executor-a",
            started_at=now,
        ),
        bearer_token="token-a",
        transport=transport,
    )
    first_call = _mutation_call("call-scale-checkout-1")
    retry_call = _mutation_call("call-scale-checkout-2")

    first = await gateway.execute("cluster-a", first_call)
    replayed = await gateway.execute("cluster-a", retry_call)

    assert first == replayed
    assert replayed.data == {"replicas": 3, "resource_version": "rv-2"}
    assert transport.replicas == 3
    assert transport.side_effects == 1
    assert len(transport.requests) == 1
    assert transport.requests[0].call_id == "call-scale-checkout-1"
