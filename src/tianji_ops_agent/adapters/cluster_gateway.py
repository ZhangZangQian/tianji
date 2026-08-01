"""Authenticated control-plane gateway for per-cluster Executor connections."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from pydantic import ConfigDict, Field

from tianji_ops_agent.domain.models import SnapshotModel, ToolCall, ToolResult, thaw_json_value
from tianji_ops_agent.executor.client import ExecutorDisconnected, ExecutorTransport
from tianji_ops_agent.executor.protocol import (
    PROTOCOL_VERSION,
    ExecuteRequest,
    ExecuteResult,
    ExecutorAuthorization,
    ExecutorHeartbeat,
    ExecutorHello,
)


class ExecutorAuthenticationError(ValueError):
    """A bearer token is invalid or not bound to the claimed organization and cluster."""


class ExecutorProtocolError(ValueError):
    """A connection-level Executor message violates the negotiated protocol."""


class ClusterTokenBinding(SnapshotModel):
    """Control-plane credential record containing only a one-way bearer-token hash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    organization_id: str
    cluster_id: str
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @classmethod
    def from_token(cls, organization_id: str, cluster_id: str, token: str) -> ClusterTokenBinding:
        return cls(
            organization_id=organization_id,
            cluster_id=cluster_id,
            token_sha256=_hash_token(token),
        )


class ConnectionHealth(SnapshotModel):
    """Non-secret connection state used by health and scheduling decisions."""

    organization_id: str
    cluster_id: str
    executor_id: str | None = None
    connected: bool = False
    connected_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    active_call_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Session:
    hello: ExecutorHello
    transport: ExecutorTransport
    token_sha256: str
    connected_at: datetime


@dataclass(frozen=True)
class _IdempotentResult:
    fingerprint: str
    result: ToolResult


class ClusterGateway:
    """Authenticate Executor sessions and dispatch authorized credential-free calls."""

    def __init__(
        self,
        *,
        token_bindings: Iterable[ClusterTokenBinding],
        protocol_version: str = PROTOCOL_VERSION,
        request_timeout: timedelta = timedelta(seconds=30),
        read_only_tools: frozenset[str] = frozenset(),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if request_timeout <= timedelta(0):
            raise ValueError("request timeout must be positive")
        self._protocol_version = protocol_version
        self._request_timeout = request_timeout
        self._read_only_tools = read_only_tools
        self._clock = clock or (lambda: datetime.now(UTC))
        self._bindings = _binding_map(token_bindings)
        self._sessions: dict[str, _Session] = {}
        self._health: dict[str, ConnectionHealth] = {}
        self._seen_non_idempotent: set[tuple[str, str, str]] = set()
        self._in_flight_idempotent: dict[tuple[str, str, str], str] = {}
        self._idempotent_results: dict[tuple[str, str, str], _IdempotentResult] = {}

    def connect(
        self,
        hello: ExecutorHello,
        *,
        bearer_token: str,
        transport: ExecutorTransport,
    ) -> None:
        """Register an Executor-initiated connection after version and token binding checks."""
        if hello.protocol_version != self._protocol_version:
            raise ExecutorProtocolError("executor protocol version mismatch")
        token_sha256 = _hash_token(bearer_token)
        binding = self._bindings.get(token_sha256)
        if binding is None or not (
            hmac.compare_digest(binding.organization_id, hello.organization_id)
            and hmac.compare_digest(binding.cluster_id, hello.cluster_id)
        ):
            raise ExecutorAuthenticationError("executor token binding rejected")
        connected_at = self._now()
        self._sessions[hello.cluster_id] = _Session(
            hello=hello,
            transport=transport,
            token_sha256=token_sha256,
            connected_at=connected_at,
        )
        self._health[hello.cluster_id] = ConnectionHealth(
            organization_id=hello.organization_id,
            cluster_id=hello.cluster_id,
            executor_id=hello.executor_id,
            connected=True,
            connected_at=connected_at,
        )

    def replace_token_bindings(self, bindings: Iterable[ClusterTokenBinding]) -> None:
        """Rotate accepted token hashes and close sessions whose binding was removed."""
        replacement = _binding_map(bindings)
        self._bindings = replacement
        for cluster_id, session in tuple(self._sessions.items()):
            binding = replacement.get(session.token_sha256)
            if binding is None or (
                binding.organization_id != session.hello.organization_id
                or binding.cluster_id != session.hello.cluster_id
            ):
                self.disconnect(cluster_id, executor_id=session.hello.executor_id)

    def disconnect(self, cluster_id: str, *, executor_id: str) -> None:
        """Remove only the connection generation named by the disconnect event."""
        session = self._sessions.get(cluster_id)
        if session is None or session.hello.executor_id != executor_id:
            return
        del self._sessions[cluster_id]
        prior = self._health.get(cluster_id)
        self._health[cluster_id] = ConnectionHealth(
            organization_id=session.hello.organization_id,
            cluster_id=cluster_id,
            executor_id=executor_id,
            connected=False,
            connected_at=session.connected_at,
            last_heartbeat_at=prior.last_heartbeat_at if prior is not None else None,
            active_call_ids=prior.active_call_ids if prior is not None else (),
        )

    def record_heartbeat(self, heartbeat: ExecutorHeartbeat) -> None:
        """Update connection health without interpreting in-flight operation outcomes."""
        session = self._sessions.get(heartbeat.cluster_id)
        if session is None:
            raise ExecutorProtocolError("heartbeat has no active executor connection")
        if heartbeat.protocol_version != self._protocol_version:
            raise ExecutorProtocolError("heartbeat protocol version mismatch")
        if (
            heartbeat.organization_id != session.hello.organization_id
            or heartbeat.executor_id != session.hello.executor_id
        ):
            raise ExecutorProtocolError("heartbeat identity mismatch")
        prior = self._health[heartbeat.cluster_id]
        if (
            prior.last_heartbeat_at is not None
            and heartbeat.sent_at < prior.last_heartbeat_at
        ):
            raise ExecutorProtocolError("heartbeat moved backwards")
        self._health[heartbeat.cluster_id] = prior.model_copy(
            update={
                "last_heartbeat_at": heartbeat.sent_at,
                "active_call_ids": heartbeat.active_call_ids,
            }
        )

    def connection_health(self, cluster_id: str) -> ConnectionHealth:
        """Return a stable health snapshot without transport or credential details."""
        health = self._health.get(cluster_id)
        if health is not None:
            return health
        return ConnectionHealth(organization_id="unknown", cluster_id=cluster_id)

    async def execute(self, cluster_id: str, call: ToolCall) -> ToolResult:
        """Dispatch one authorized ToolCall, rejecting unsafe replay and correlation failures."""
        session = self._sessions.get(cluster_id)
        if session is None:
            return _failure(
                "executor_unavailable",
                retryable=call.name in self._read_only_tools,
                summary="No authenticated Executor connection is available.",
            )
        scope_failure = self._validate_scope(session, cluster_id, call)
        if scope_failure is not None:
            return scope_failure

        now = self._now()
        operation_kind: Literal["read", "mutation"] = (
            "read" if call.name in self._read_only_tools else "mutation"
        )
        idempotency_key = _idempotency_key(call, operation_kind)
        request = ExecuteRequest(
            protocol_version=self._protocol_version,
            call_id=call.id,
            cluster_id=cluster_id,
            organization_id=call.scope.organization_id,
            tool=call.name,
            arguments=call.arguments,
            deadline=now + self._request_timeout,
            idempotency_key=idempotency_key,
            operation_kind=operation_kind,
            authorized_scope=ExecutorAuthorization(
                organization_id=call.scope.organization_id,
                actor_id=call.actor.id,
                environment=call.scope.environment,
                namespaces=call.scope.namespaces,
                roles=tuple(call.actor.roles),
            ),
        )
        fingerprint = _request_fingerprint(request)
        duplicate = self._claim_request(request, fingerprint)
        if duplicate is not None:
            return duplicate

        try:
            envelope = await session.transport.send(request)
        except (ExecutorDisconnected, TimeoutError, OSError):
            if self._sessions.get(cluster_id) is session:
                self.disconnect(cluster_id, executor_id=session.hello.executor_id)
            result = _disconnect_result(request)
        else:
            result = self._accept_result(session, request, envelope)
        self._finish_request(request, fingerprint, result)
        return result

    def _validate_scope(
        self,
        session: _Session,
        cluster_id: str,
        call: ToolCall,
    ) -> ToolResult | None:
        if call.scope.cluster != cluster_id:
            return _failure(
                "executor_cluster_scope_mismatch",
                retryable=False,
                summary="Tool call cluster scope does not match the selected Executor.",
            )
        if (
            call.scope.organization_id != session.hello.organization_id
            or call.actor.organization_id != session.hello.organization_id
        ):
            return _failure(
                "executor_organization_scope_mismatch",
                retryable=False,
                summary="Tool call organization does not match the Executor binding.",
            )
        return None

    def _claim_request(self, request: ExecuteRequest, fingerprint: str) -> ToolResult | None:
        if request.idempotency_key is None:
            key = (cast(str, request.organization_id), request.cluster_id, request.call_id)
            if key in self._seen_non_idempotent:
                return _failure(
                    "duplicate_non_idempotent_call",
                    retryable=False,
                    summary="Duplicate non-idempotent call was rejected.",
                )
            self._seen_non_idempotent.add(key)
            return None

        key = (cast(str, request.organization_id), request.cluster_id, request.idempotency_key)
        completed = self._idempotent_results.get(key)
        if completed is not None:
            if completed.fingerprint != fingerprint:
                return _failure(
                    "idempotency_key_conflict",
                    retryable=False,
                    summary="Idempotency key was reused for a different request.",
                )
            return completed.result
        in_flight = self._in_flight_idempotent.get(key)
        if in_flight is not None:
            return _failure(
                "idempotent_call_in_flight" if in_flight == fingerprint else "idempotency_key_conflict",
                retryable=False,
                summary="Idempotent request is already in flight.",
            )
        self._in_flight_idempotent[key] = fingerprint
        return None

    def _accept_result(
        self,
        session: _Session,
        request: ExecuteRequest,
        envelope: ExecuteResult,
    ) -> ToolResult:
        if self._sessions.get(request.cluster_id) is not session:
            return _disconnect_result(request)
        if envelope.protocol_version != self._protocol_version:
            return _failure(
                "executor_protocol_mismatch",
                retryable=False,
                summary="Executor result protocol version did not match the request.",
            )
        if envelope.call_id != request.call_id:
            return _failure(
                "executor_call_id_mismatch",
                retryable=False,
                summary="Executor result did not match the requested call.",
            )
        if envelope.completed_at >= request.deadline or self._now() >= request.deadline:
            return _failure(
                "executor_deadline_expired",
                retryable=False,
                summary="Executor result arrived after the authorized deadline.",
            )
        return envelope.result

    def _finish_request(
        self,
        request: ExecuteRequest,
        fingerprint: str,
        result: ToolResult,
    ) -> None:
        if request.idempotency_key is None:
            return
        key = (cast(str, request.organization_id), request.cluster_id, request.idempotency_key)
        self._in_flight_idempotent.pop(key, None)
        self._idempotent_results[key] = _IdempotentResult(fingerprint=fingerprint, result=result)

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("gateway clock must return a timezone-aware datetime")
        return value.astimezone(UTC)


def _binding_map(bindings: Iterable[ClusterTokenBinding]) -> dict[str, ClusterTokenBinding]:
    result: dict[str, ClusterTokenBinding] = {}
    for binding in bindings:
        if binding.token_sha256 in result:
            raise ValueError("duplicate executor token hash")
        result[binding.token_sha256] = binding
    return result


def _hash_token(token: str) -> str:
    if not token:
        raise ExecutorAuthenticationError("executor bearer token must not be empty")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _idempotency_key(
    call: ToolCall,
    operation_kind: Literal["read", "mutation"],
) -> str | None:
    claimed = call.arguments.get("idempotency_key")
    if isinstance(claimed, str) and claimed.strip():
        return claimed.strip()
    if operation_kind == "read":
        return call.id
    return None


def _request_fingerprint(request: ExecuteRequest) -> str:
    payload = {
        "organization_id": request.organization_id,
        "cluster_id": request.cluster_id,
        "tool": request.tool,
        "arguments": thaw_json_value(request.arguments),
        "operation_kind": request.operation_kind,
        "authorized_scope": (
            request.authorized_scope.model_dump(mode="json")
            if request.authorized_scope is not None
            else None
        ),
    }
    canonical = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _disconnect_result(request: ExecuteRequest) -> ToolResult:
    if request.operation_kind == "mutation":
        return _failure(
            "mutation_outcome_unknown",
            retryable=False,
            summary="Executor disconnected while mutation outcome was unknown.",
            data={"outcome": "unknown"},
        )
    return _failure(
        "executor_unavailable",
        retryable=True,
        summary="Executor disconnected before a read result arrived.",
    )


def _failure(
    error_code: str,
    *,
    retryable: bool,
    summary: str,
    data: dict[str, object] | None = None,
) -> ToolResult:
    return ToolResult.failed(
        error_code=error_code,
        retryable=retryable,
        summary=summary,
        data=data,
    )
