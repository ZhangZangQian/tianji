from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from pydantic import ValidationError

from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.protocol import (
    ClusterWideMutationGrant,
    ExecuteRequest,
    ExecuteResult,
    ExecutorHeartbeat,
    ExecutorHello,
)


def test_execute_request_round_trips_without_credentials() -> None:
    """Would fail if the request wire contract leaked or required cluster credentials."""
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        tool="resource_query",
        arguments={"kind": "Pod", "namespace": "payments"},
        deadline="2026-08-01T01:00:00Z",
        idempotency_key="run-1:call-1",
    )

    encoded = request.model_dump_json()

    assert "kubeconfig" not in encoded.lower()
    assert "credential" not in encoded.lower()
    assert ExecuteRequest.model_validate_json(encoded) == request


def test_execute_request_freezes_nested_arguments_and_uses_canonical_utc() -> None:
    """Would fail if callers could mutate an authorized request after validation."""
    arguments = {"selector": {"labels": ["app=api", "tier=web"]}}
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        tool="resource_query",
        arguments=arguments,
        deadline="2026-08-01T09:00:00+08:00",
    )
    arguments["selector"] = {"labels": ["changed"]}

    assert request.arguments["selector"] == {"labels": ("app=api", "tier=web")}
    assert '"deadline":"2026-08-01T01:00:00Z"' in request.model_dump_json()
    with pytest.raises(TypeError):
        request.arguments["new"] = "value"  # type: ignore[index]


@pytest.mark.parametrize(
    "arguments",
    [
        {"kubeconfig": "apiVersion: v1"},
        {"nested": {"credentials": {"username": "ops"}}},
        {"authorization": "Bearer cluster-secret"},
        {"apiKey": "cluster-secret"},
    ],
)
def test_execute_request_rejects_credential_bearing_arguments(
    arguments: dict[str, object],
) -> None:
    """Would fail if central-to-cluster messages could become a credential tunnel."""
    with pytest.raises(ValidationError):
        ExecuteRequest(
            protocol_version="1",
            call_id="call-1",
            cluster_id="cluster-a",
            tool="resource_query",
            arguments=arguments,
            deadline="2026-08-01T01:00:00Z",
        )


def test_protocol_rejects_naive_deadlines_and_unknown_fields() -> None:
    """Would fail if deadline comparison were timezone-dependent or envelopes were loose."""
    with pytest.raises(ValidationError):
        ExecuteRequest(
            protocol_version="1",
            call_id="call-1",
            cluster_id="cluster-a",
            tool="resource_query",
            arguments={},
            deadline="2026-08-01T01:00:00",
        )

    with pytest.raises(ValidationError):
        ExecuteRequest.model_validate(
            {
                "protocol_version": "1",
                "call_id": "call-1",
                "cluster_id": "cluster-a",
                "tool": "resource_query",
                "arguments": {},
                "deadline": "2026-08-01T01:00:00Z",
                "kubeconfig": "forbidden",
            }
        )


def test_hello_heartbeat_and_result_round_trip_as_versioned_messages() -> None:
    """Would fail if connection and result messages lost identity or version metadata."""
    hello = ExecutorHello(
        protocol_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        executor_id="executor-1",
        started_at="2026-08-01T00:00:00Z",
        capabilities=("resource_query", "resource_query"),
    )
    heartbeat = ExecutorHeartbeat(
        protocol_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        executor_id="executor-1",
        sent_at="2026-08-01T00:00:30Z",
        active_call_ids=("call-2", "call-1", "call-1"),
    )
    result = ExecuteResult(
        protocol_version="1",
        call_id="call-1",
        completed_at="2026-08-01T00:00:02Z",
        result=ToolResult.succeeded(
            summary="One pod found.",
            data={"items": [{"name": "api-0"}]},
        ),
    )

    assert hello.capabilities == ("resource_query",)
    assert heartbeat.active_call_ids == ("call-1", "call-2")
    assert ExecutorHello.model_validate_json(hello.model_dump_json()) == hello
    assert ExecutorHeartbeat.model_validate_json(heartbeat.model_dump_json()) == heartbeat
    assert ExecuteResult.model_validate_json(result.model_dump_json()) == result
    assert result.completed_at == datetime(2026, 8, 1, 0, 0, 2, tzinfo=UTC)


def test_execute_result_rejects_credential_bearing_data() -> None:
    """Would fail if an Executor could return kubeconfig or credential material upstream."""
    with pytest.raises(ValidationError):
        ExecuteResult(
            protocol_version="1",
            call_id="call-1",
            completed_at="2026-08-01T00:00:02Z",
            result=ToolResult.succeeded(
                summary="unsafe",
                data={"nested": {"client_secret": "cluster-secret"}},
            ),
        )


def test_execute_result_rejects_unknown_nested_wire_fields() -> None:
    """Would fail if ignored nested fields could bypass the strict result envelope."""
    with pytest.raises(ValidationError):
        ExecuteResult.model_validate(
            {
                "protocol_version": "1",
                "call_id": "call-1",
                "completed_at": "2026-08-01T00:00:02Z",
                "result": {
                    "status": "success",
                    "summary": "complete",
                    "unexpected": "must not be ignored",
                },
            }
        )


def test_cluster_wide_mutation_grant_is_versioned_bound_and_credential_free() -> None:
    """Would fail if cluster-wide authority were an unscoped boolean or credential-bearing claim."""
    grant = ClusterWideMutationGrant(
        grant_version="1",
        organization_id="org-1",
        cluster_id="cluster-a",
        call_id="call-1",
        policy_rule_id="admin.cluster_wide_change",
        issued_at="2026-08-01T00:00:00Z",
        expires_at="2026-08-01T00:01:00Z",
    )

    encoded = grant.model_dump_json()

    assert ClusterWideMutationGrant.model_validate_json(encoded) == grant
    assert "token" not in encoded.lower()
    assert "credential" not in encoded.lower()
    with pytest.raises(ValidationError):
        grant.model_copy(update={"expires_at": "2026-07-31T23:59:59Z"})


@pytest.mark.parametrize(
    "overrides, error_code, expected_summary",
    [
        (
            {"deadline": datetime(2026, 8, 1, tzinfo=UTC) - timedelta(seconds=1)},
            "deadline_expired",
            "Executor 请求已超过截止时间。",
        ),
        (
            {"tool": "unsupported_tool"},
            "unsupported_executor_tool",
            "Executor 不支持该工具。",
        ),
        (
            {"tool": "resource_change", "operation_kind": "read"},
            "operation_kind_mismatch",
            "Kubernetes 变更需要 mutation 请求。",
        ),
        (
            {"tool": "resource_change", "operation_kind": "mutation", "arguments": {}},
            "change_phase_required",
            "Kubernetes 变更阶段必须是 preview 或 apply。",
        ),
        (
            {"tool": "shell_run", "arguments": {}},
            "shell_sandbox_unavailable",
            "此 Executor 未配置受限 Shell 执行。",
        ),
    ],
)
async def test_handler_summaries_localize_zh_requests(
    overrides: dict[str, object],
    error_code: str,
    expected_summary: str,
) -> None:
    """Would fail if Executor-side failure summaries stayed hardcoded English."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(cast(Any, object()), clock=lambda: now)
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        locale="zh-CN",
        tool="resource_query",
        arguments={"kind": "Pod"},
        deadline=now + timedelta(minutes=1),
        operation_kind="mutation",
    )
    request = request.model_copy(update=cast(dict[str, object], overrides))

    envelope = await handler.handle(request)

    assert envelope.result.error_code == error_code
    assert envelope.result.summary == expected_summary


async def test_handler_summaries_keep_english_for_default_locale() -> None:
    """Would fail if the default en-US request stopped receiving English summaries."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(cast(Any, object()), clock=lambda: now)
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        tool="resource_query",
        arguments={"kind": "Pod"},
        deadline=now - timedelta(seconds=1),
    )

    envelope = await handler.handle(request)

    assert envelope.result.error_code == "deadline_expired"
    assert envelope.result.summary == "Executor request deadline expired."
