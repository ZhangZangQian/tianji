"""Authenticated control-plane gateway for per-cluster Executor connections."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import uuid4

from pydantic import ConfigDict, Field

from tianji_ops_agent.domain.models import SnapshotModel, ToolCall, ToolResult, thaw_json_value
from tianji_ops_agent.executor.client import ExecutorDisconnected, ExecutorTransport
from tianji_ops_agent.executor.protocol import (
    PROTOCOL_VERSION,
    ClusterWideMutationGrant,
    ExecuteRequest,
    ExecuteResult,
    ExecutorAuthorization,
    ExecutorHeartbeat,
    ExecutorHello,
)
from tianji_ops_agent.i18n import tr

type ReplayKey = tuple[str, str, str, str]


class ExecutorAuthenticationError(ValueError):
    """A bearer token is invalid or not bound to the claimed organization and cluster."""


class ExecutorProtocolError(ValueError):
    """A connection-level Executor message violates the negotiated protocol."""


class ClusterTokenBinding(SnapshotModel):
    """Control-plane credential record containing only a one-way bearer-token hash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    organization_id: str
    cluster_id: str
    executor_id: str
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @classmethod
    def from_token(
        cls,
        organization_id: str,
        cluster_id: str,
        token: str,
        executor_id: str,
    ) -> ClusterTokenBinding:
        return cls(
            organization_id=organization_id,
            cluster_id=cluster_id,
            executor_id=executor_id,
            token_sha256=_hash_token(token),
        )


class ExecutorConnection(SnapshotModel):
    """Opaque connection generation required for lifecycle events from a transport adapter."""

    organization_id: str
    cluster_id: str
    executor_id: str
    generation: str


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
    connection: ExecutorConnection
    transport: ExecutorTransport
    token_sha256: str
    connected_at: datetime


@dataclass(frozen=True)
class _ReplayEntry:
    fingerprint: str
    recorded_at: datetime
    result: ToolResult | None
    protects_mutation: bool


class ClusterGateway:
    """Authenticate Executor sessions and dispatch authorized credential-free calls."""

    def __init__(
        self,
        *,
        token_bindings: Iterable[ClusterTokenBinding],
        protocol_version: str = PROTOCOL_VERSION,
        request_timeout: timedelta = timedelta(seconds=30),
        read_only_tools: frozenset[str] = frozenset(),
        replay_ttl: timedelta = timedelta(hours=24),
        max_replay_entries: int = 10_000,
        max_future_heartbeat_skew: timedelta = timedelta(seconds=30),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if request_timeout <= timedelta(0):
            raise ValueError("request timeout must be positive")
        if replay_ttl <= timedelta(0):
            raise ValueError("replay TTL must be positive")
        if max_replay_entries <= 0:
            raise ValueError("maximum replay entries must be positive")
        if max_future_heartbeat_skew < timedelta(0):
            raise ValueError("maximum future heartbeat skew cannot be negative")
        self._protocol_version = protocol_version
        self._request_timeout = request_timeout
        self._read_only_tools = read_only_tools
        self._replay_ttl = replay_ttl
        self._max_replay_entries = max_replay_entries
        self._max_future_heartbeat_skew = max_future_heartbeat_skew
        self._clock = clock or (lambda: datetime.now(UTC))
        self._bindings = _binding_tuple(token_bindings)
        self._sessions: dict[str, _Session] = {}
        self._health: dict[str, ConnectionHealth] = {}
        self._in_flight_non_idempotent: set[ReplayKey] = set()
        self._in_flight_idempotent: dict[ReplayKey, str] = {}
        self._in_flight_mutations: set[ReplayKey] = set()
        self._replay: OrderedDict[ReplayKey, _ReplayEntry] = OrderedDict()

    def connect(
        self,
        hello: ExecutorHello,
        *,
        bearer_token: str,
        transport: ExecutorTransport,
    ) -> ExecutorConnection:
        """Register an Executor connection and return its opaque lifecycle generation."""
        if hello.protocol_version != self._protocol_version:
            raise ExecutorProtocolError("executor protocol version mismatch")
        token_sha256 = _hash_token(bearer_token)
        binding = _find_binding(self._bindings, token_sha256)
        if binding is None or not (
            hmac.compare_digest(binding.organization_id, hello.organization_id)
            and hmac.compare_digest(binding.cluster_id, hello.cluster_id)
            and hmac.compare_digest(binding.executor_id, hello.executor_id)
        ):
            raise ExecutorAuthenticationError("executor token binding rejected")
        connected_at = self._now()
        connection = ExecutorConnection(
            organization_id=hello.organization_id,
            cluster_id=hello.cluster_id,
            executor_id=hello.executor_id,
            generation=str(uuid4()),
        )
        self._sessions[hello.cluster_id] = _Session(
            hello=hello,
            connection=connection,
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
        return connection

    def replace_token_bindings(self, bindings: Iterable[ClusterTokenBinding]) -> None:
        """Rotate accepted token hashes and close sessions whose binding was removed."""
        replacement = _binding_tuple(bindings)
        self._bindings = replacement
        for session in tuple(self._sessions.values()):
            binding = _find_binding(replacement, session.token_sha256)
            if binding is None or (
                binding.organization_id != session.hello.organization_id
                or binding.cluster_id != session.hello.cluster_id
                or binding.executor_id != session.hello.executor_id
            ):
                self.disconnect(session.connection)

    def disconnect(self, connection: ExecutorConnection) -> None:
        """Remove only the exact opaque connection generation named by the event."""
        session = self._sessions.get(connection.cluster_id)
        if session is None or session.connection != connection:
            return
        del self._sessions[connection.cluster_id]
        prior = self._health.get(connection.cluster_id)
        self._health[connection.cluster_id] = ConnectionHealth(
            organization_id=session.hello.organization_id,
            cluster_id=connection.cluster_id,
            executor_id=connection.executor_id,
            connected=False,
            connected_at=session.connected_at,
            last_heartbeat_at=prior.last_heartbeat_at if prior is not None else None,
            active_call_ids=prior.active_call_ids if prior is not None else (),
        )

    def record_heartbeat(self, heartbeat: ExecutorHeartbeat) -> None:
        """Update health for one exact connection generation without inferring call outcomes."""
        session = self._sessions.get(heartbeat.cluster_id)
        if session is None:
            raise ExecutorProtocolError("heartbeat has no active executor connection")
        if heartbeat.protocol_version != self._protocol_version:
            raise ExecutorProtocolError("heartbeat protocol version mismatch")
        if (
            heartbeat.organization_id != session.hello.organization_id
            or heartbeat.executor_id != session.hello.executor_id
            or heartbeat.connection_generation is None
            or not hmac.compare_digest(
                heartbeat.connection_generation,
                session.connection.generation,
            )
        ):
            raise ExecutorProtocolError("heartbeat identity mismatch")
        now = self._now()
        if heartbeat.sent_at > now + self._max_future_heartbeat_skew:
            raise ExecutorProtocolError("heartbeat exceeds allowed future clock skew")
        prior = self._health[heartbeat.cluster_id]
        if prior.last_heartbeat_at is not None and heartbeat.sent_at < prior.last_heartbeat_at:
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

    def connection_healths(self, organization_id: str) -> tuple[ConnectionHealth, ...]:
        """Return non-secret connection observations for one organization only."""
        return tuple(
            sorted(
                (
                    health
                    for health in self._health.values()
                    if health.organization_id == organization_id
                ),
                key=lambda health: health.cluster_id,
            )
        )

    async def execute(
        self,
        cluster_id: str,
        call: ToolCall,
        *,
        cluster_wide_mutation_grant: ClusterWideMutationGrant | None = None,
        locale: str = "en-US",
    ) -> ToolResult:
        """Dispatch one authorized ToolCall with bounded replay and conservative uncertainty."""
        session = self._sessions.get(cluster_id)
        if session is None:
            return _failure(
                "executor_unavailable",
                retryable=call.name in self._read_only_tools,
                summary=tr("tools.no_connection", locale),
            )
        scope_failure = self._validate_scope(session, cluster_id, call, locale=locale)
        if scope_failure is not None:
            return scope_failure

        now = self._now()
        operation_kind: Literal["read", "mutation"] = (
            "read" if call.name in self._read_only_tools else "mutation"
        )
        grant_failure = _validate_cluster_wide_grant(
            cluster_wide_mutation_grant,
            call=call,
            cluster_id=cluster_id,
            operation_kind=operation_kind,
            now=now,
            locale=locale,
        )
        if grant_failure is not None:
            return grant_failure
        deadline = now + self._request_timeout
        if cluster_wide_mutation_grant is not None:
            deadline = min(deadline, cluster_wide_mutation_grant.expires_at)
        wire_arguments = cast(Mapping[str, object], thaw_json_value(call.arguments))
        request = ExecuteRequest(
            protocol_version=self._protocol_version,
            call_id=call.id,
            cluster_id=cluster_id,
            organization_id=call.scope.organization_id,
            tool=call.name,
            arguments=wire_arguments,
            deadline=deadline,
            idempotency_key=_idempotency_key(call, operation_kind),
            operation_kind=operation_kind,
            authorized_scope=ExecutorAuthorization(
                organization_id=call.scope.organization_id,
                actor_id=call.actor.id,
                environment=call.scope.environment,
                namespaces=call.scope.namespaces,
                roles=_canonical_roles(call.actor.roles),
                cluster_wide_mutation_grant=cluster_wide_mutation_grant,
            ),
            locale=locale,
        )
        fingerprint = _request_fingerprint(request)
        duplicate = self._claim_request(request, fingerprint, now=now)
        if duplicate is not None:
            return duplicate

        result: ToolResult | None = None
        try:
            local_timeout_seconds = (request.deadline - now).total_seconds()
            async with asyncio.timeout(local_timeout_seconds):
                envelope = await session.transport.send(request)
            result = self._accept_result(session, request, envelope)
        except TimeoutError:
            result = _interrupted_result(request, read_error_code="executor_timeout")
        except asyncio.CancelledError:
            result = _interrupted_result(request, read_error_code="executor_cancelled")
            raise
        except (ExecutorDisconnected, OSError):
            if self._sessions.get(cluster_id) is session:
                self.disconnect(session.connection)
            result = _disconnect_result(request)
        except Exception:  # noqa: BLE001 - transport boundary must finalize replay state safely
            if self._sessions.get(cluster_id) is session:
                self.disconnect(session.connection)
            result = _disconnect_result(request)
        finally:
            if result is None:
                result = _interrupted_result(request, read_error_code="executor_interrupted")
            self._finish_request(request, fingerprint, result)
        return result

    def _validate_scope(
        self,
        session: _Session,
        cluster_id: str,
        call: ToolCall,
        *,
        locale: str,
    ) -> ToolResult | None:
        if call.scope.cluster != cluster_id:
            return _failure(
                "executor_cluster_scope_mismatch",
                retryable=False,
                summary=tr("tools.scope_mismatch", locale),
            )
        if (
            call.scope.organization_id != session.hello.organization_id
            or call.actor.organization_id != session.hello.organization_id
        ):
            return _failure(
                "executor_organization_scope_mismatch",
                retryable=False,
                summary=tr("tools.org_mismatch", locale),
            )
        return None

    def _claim_request(
        self,
        request: ExecuteRequest,
        fingerprint: str,
        *,
        now: datetime,
    ) -> ToolResult | None:
        self._purge_replay(now)
        key = _replay_key(request)
        if request.idempotency_key is None:
            if key in self._in_flight_non_idempotent or key in self._replay:
                return _failure(
                    "duplicate_non_idempotent_call",
                    retryable=False,
                    summary=tr("tools.duplicate_call", request.locale),
                )
            capacity_failure = self._reserve_mutation_capacity(request, key)
            if capacity_failure is not None:
                return capacity_failure
            self._in_flight_non_idempotent.add(key)
            return None

        completed = self._replay.get(key)
        if completed is not None:
            if not hmac.compare_digest(completed.fingerprint, fingerprint):
                return _failure(
                    "idempotency_key_conflict",
                    retryable=False,
                    summary=tr("tools.idempotency_key_reused", request.locale),
                )
            if completed.result is None:
                return _failure(
                    "idempotency_record_incomplete",
                    retryable=False,
                    summary=tr("tools.idempotency_record_missing", request.locale),
                )
            return completed.result
        in_flight = self._in_flight_idempotent.get(key)
        if in_flight is not None:
            conflict = not hmac.compare_digest(in_flight, fingerprint)
            return _failure(
                "idempotency_key_conflict" if conflict else "idempotent_call_in_flight",
                retryable=not conflict,
                summary=(
                    tr("tools.idempotency_key_reused", request.locale)
                    if conflict
                    else tr("tools.idempotent_in_flight", request.locale)
                ),
            )
        capacity_failure = self._reserve_mutation_capacity(request, key)
        if capacity_failure is not None:
            return capacity_failure
        self._in_flight_idempotent[key] = fingerprint
        return None

    def _reserve_mutation_capacity(
        self,
        request: ExecuteRequest,
        key: ReplayKey,
    ) -> ToolResult | None:
        if request.operation_kind != "mutation":
            return None
        protected_replay_entries = sum(entry.protects_mutation for entry in self._replay.values())
        if protected_replay_entries + len(self._in_flight_mutations) >= self._max_replay_entries:
            return _failure(
                "mutation_replay_capacity_exhausted",
                retryable=True,
                summary=tr("tools.capacity_exhausted", request.locale),
            )
        self._in_flight_mutations.add(key)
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
                summary=tr("tools.protocol_version_mismatch", request.locale),
            )
        if envelope.call_id != request.call_id:
            return _failure(
                "executor_call_id_mismatch",
                retryable=False,
                summary=tr("tools.result_mismatch", request.locale),
            )
        if envelope.completed_at >= request.deadline or self._now() >= request.deadline:
            return _failure(
                "executor_deadline_expired",
                retryable=False,
                summary=tr("tools.deadline_exceeded", request.locale),
            )
        return envelope.result

    def _finish_request(
        self,
        request: ExecuteRequest,
        fingerprint: str,
        result: ToolResult,
    ) -> None:
        key = _replay_key(request)
        self._in_flight_mutations.discard(key)
        if request.idempotency_key is None:
            self._in_flight_non_idempotent.discard(key)
            self._store_replay(
                key,
                _ReplayEntry(
                    fingerprint=fingerprint,
                    recorded_at=self._now(),
                    result=None,
                    protects_mutation=True,
                ),
            )
            return
        self._in_flight_idempotent.pop(key, None)
        if request.operation_kind == "read" and result.retryable:
            return
        self._store_replay(
            key,
            _ReplayEntry(
                fingerprint=fingerprint,
                recorded_at=self._now(),
                result=result,
                protects_mutation=request.operation_kind == "mutation",
            ),
        )

    def _store_replay(self, key: ReplayKey, entry: _ReplayEntry) -> None:
        self._purge_replay(entry.recorded_at)
        self._replay[key] = entry
        while len(self._replay) > self._max_replay_entries:
            evict_key = next(
                (
                    replay_key
                    for replay_key, replay_entry in self._replay.items()
                    if not replay_entry.protects_mutation
                ),
                None,
            )
            if evict_key is None:
                raise RuntimeError("mutation replay capacity invariant was violated")
            del self._replay[evict_key]

    def _purge_replay(self, now: datetime) -> None:
        while self._replay:
            first_key = next(iter(self._replay))
            if now - self._replay[first_key].recorded_at < self._replay_ttl:
                break
            del self._replay[first_key]

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("gateway clock must return a timezone-aware datetime")
        return value.astimezone(UTC)


def _binding_tuple(bindings: Iterable[ClusterTokenBinding]) -> tuple[ClusterTokenBinding, ...]:
    result: list[ClusterTokenBinding] = []
    for binding in bindings:
        if any(
            hmac.compare_digest(existing.token_sha256, binding.token_sha256) for existing in result
        ):
            raise ValueError("duplicate executor token hash")
        result.append(binding)
    return tuple(result)


_CANONICAL_ROLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")


def _canonical_roles(roles: Iterable[str]) -> tuple[str, ...]:
    """Forward only canonical identifier roles to the executor.

    Control-plane wildcard claims (e.g. ``cluster:*``, ``environment:*``) are
    authorization-layer concepts that the executor never interprets; they are
    filtered out so the wire ``ExecutorAuthorization.roles`` satisfies the
    executor's canonical-identifier contract.
    """
    return tuple(sorted({role for role in roles if _CANONICAL_ROLE.fullmatch(role)}))


def _find_binding(
    bindings: tuple[ClusterTokenBinding, ...],
    token_sha256: str,
) -> ClusterTokenBinding | None:
    matched: ClusterTokenBinding | None = None
    for binding in bindings:
        if hmac.compare_digest(binding.token_sha256, token_sha256):
            matched = binding
    return matched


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
        base = claimed.strip()
        phase = call.arguments.get("phase")
        if call.name == "resource_change" and phase in {"preview", "apply"}:
            return f"{base}:{phase}"
        return base
    if operation_kind == "read":
        return call.id
    return None


def _replay_key(request: ExecuteRequest) -> ReplayKey:
    organization_id = cast(str, request.organization_id)
    if request.idempotency_key is None:
        return ("call", organization_id, request.cluster_id, request.call_id)
    return ("idempotency", organization_id, request.cluster_id, request.idempotency_key)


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


def _validate_cluster_wide_grant(
    grant: ClusterWideMutationGrant | None,
    *,
    call: ToolCall,
    cluster_id: str,
    operation_kind: Literal["read", "mutation"],
    now: datetime,
    locale: str,
) -> ToolResult | None:
    if grant is None:
        return None
    valid = (
        operation_kind == "mutation"
        and grant.grant_version == "1"
        and grant.organization_id == call.scope.organization_id
        and grant.cluster_id == cluster_id
        and grant.call_id == call.id
        and grant.issued_at <= now < grant.expires_at
    )
    if valid:
        return None
    return _failure(
        "invalid_cluster_wide_mutation_grant",
        retryable=False,
        summary=tr("tools.grant_mismatch", locale),
    )


def _interrupted_result(request: ExecuteRequest, *, read_error_code: str) -> ToolResult:
    if request.operation_kind == "mutation":
        return _unknown_mutation_result(request.locale)
    return _failure(
        read_error_code,
        retryable=True,
        summary=tr("tools.read_incomplete", request.locale),
    )


def _disconnect_result(request: ExecuteRequest) -> ToolResult:
    if request.operation_kind == "mutation":
        return _unknown_mutation_result(request.locale)
    return _failure(
        "executor_unavailable",
        retryable=True,
        summary=tr("tools.executor_disconnected", request.locale),
    )


def _unknown_mutation_result(locale: str) -> ToolResult:
    return _failure(
        "mutation_outcome_unknown",
        retryable=False,
        summary=tr("tools.operation_outcome_unknown", locale),
        data={"outcome": "unknown"},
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
