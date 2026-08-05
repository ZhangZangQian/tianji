"""Framework-neutral immutable approval lifecycle and resume orchestration."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol, cast

from pydantic import Field, field_serializer, field_validator

from tianji_ops_agent.agent.events import ApprovalNeeded, RunResumed
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    Scope,
    SnapshotModel,
    ToolResult,
    freeze_json_mapping,
    thaw_json_value,
)
from tianji_ops_agent.evidence.bounds import bound_text
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.repositories import (
    ApprovalGenerationRecord,
    ApprovalRecord,
    RepositoryBundle,
)

_MAX_PUBLIC_TEXT_BYTES = 512
_MAX_DECISION_REASON_BYTES = 2_048


class ApprovalError(RuntimeError):
    """Base class for expected fail-closed approval outcomes."""


class ApprovalAlreadyDecided(ApprovalError):
    """The single-shot decision was already consumed."""


class ApprovalBindingMismatch(ApprovalError):
    """The approval does not belong to the supplied call/run/checkpoint context."""


class ApprovalExpired(ApprovalError):
    """The immutable approval deadline has passed."""


class ApprovalUnauthorized(ApprovalError):
    """The authenticated actor may not decide this approval."""


class ApprovalNotFound(ApprovalError):
    """The requested approval does not exist."""


class _Unset:
    pass


_UNSET = _Unset()


class CheckpointBinding(SnapshotModel):
    """Exact persisted LangGraph checkpoint interrupt location without framework types."""

    thread_id: str = Field(min_length=1, max_length=512)
    checkpoint_namespace: str = Field(
        default='{"path":[],"version":1}',
        max_length=512,
    )
    interrupt_id: str = Field(min_length=1, max_length=512)

    @field_validator("checkpoint_namespace", mode="before")
    @classmethod
    def canonicalize_namespace(cls, value: object) -> str:
        return canonical_checkpoint_namespace(value)


class ApprovalPrincipal(SnapshotModel):
    """Trusted authenticated approval identity with explicit target-scope claims."""

    id: str
    organization_id: str
    roles: frozenset[str] = frozenset()
    environments: frozenset[str] = frozenset()
    clusters: frozenset[str] = frozenset()
    namespaces: frozenset[str] = frozenset()
    all_environments: bool = False
    all_clusters: bool = False
    all_namespaces: bool = False

    @classmethod
    def from_actor(cls, actor: Actor) -> ApprovalPrincipal:
        """Compatibility adapter for trusted auth backends that still expose Actor."""
        return cls(
            id=actor.id,
            organization_id=actor.organization_id,
            roles=frozenset(
                role
                for role in actor.roles
                if not role.startswith(("environment:", "cluster:", "namespace:"))
            ),
            environments=_role_claims(actor.roles, "environment"),
            clusters=_role_claims(actor.roles, "cluster"),
            namespaces=_role_claims(actor.roles, "namespace"),
            all_environments="environment:*" in actor.roles,
            all_clusters="cluster:*" in actor.roles,
            all_namespaces="namespace:*" in actor.roles,
        )


class PreparedApproval(SnapshotModel):
    """Secret-free immutable snapshot safe to place in an interrupt/checkpoint."""

    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    organization_id: str
    expires_at: datetime
    target_scope: Scope | None = None
    public_payload: Mapping[str, object]

    @field_validator("public_payload", mode="after")
    @classmethod
    def freeze_public_payload(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        return freeze_json_mapping(value)

    @field_serializer("public_payload")
    def serialize_public_payload(self, value: Mapping[str, object]) -> dict[str, object]:
        return cast(dict[str, object], thaw_json_value(value))


class ApprovalDecision(SnapshotModel):
    """Decision delivered to one exact paused checkpoint interrupt."""

    approval_id: str
    generation_id: str
    generation_order: int = Field(ge=1)
    approved: bool
    reason: str | None = None
    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expires_at: datetime
    organization_id: str
    run_id: str
    operation_id: str | None
    checkpoint_thread_id: str
    checkpoint_namespace: str
    interrupt_id: str
    execution_key: str

    @field_validator("checkpoint_namespace", mode="before")
    @classmethod
    def canonicalize_namespace(cls, value: object) -> str:
        return canonical_checkpoint_namespace(value)


class ApprovalGrant(SnapshotModel):
    """In-memory grant passed only across the governed Agent tool boundary."""

    approval_id: str
    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    request: ApprovalRequest
    execution_key: str = Field(min_length=1, max_length=512)


class ApprovalInterruption(SnapshotModel):
    """A fresh approval pause returned by a resumed framework checkpoint."""

    checkpoint: CheckpointBinding
    prepared: PreparedApproval


class ApprovalResumer(Protocol):
    async def resume(
        self,
        binding: CheckpointBinding,
        decisions: Mapping[str, ApprovalDecision],
    ) -> Sequence[ApprovalInterruption] | None: ...


class ApproverAuthorizer(Protocol):
    def authorize(self, principal: ApprovalPrincipal, target_scope: Scope) -> bool: ...


class OrganizationApproverAuthorizer:
    """Require explicit same-organization role and target-scope authority."""

    def authorize(self, principal: ApprovalPrincipal, target_scope: Scope) -> bool:
        if (
            principal.organization_id != target_scope.organization_id
            or not principal.roles.intersection({"operator", "admin", "approver"})
        ):
            return False
        return (
            _scope_dimension_allowed(
                target_scope.environment,
                principal.environments,
                principal.all_environments,
            )
            and _scope_dimension_allowed(
                target_scope.cluster,
                principal.clusters,
                principal.all_clusters,
            )
            and all(
                namespace in principal.namespaces or principal.all_namespaces
                for namespace in target_scope.namespaces
            )
        )


class ApprovalService:
    """Persist immutable approvals and resume their exact checkpoint once."""

    def __init__(
        self,
        repositories: RepositoryBundle,
        resumer: ApprovalResumer,
        *,
        clock: Callable[[], datetime] | None = None,
        default_ttl: timedelta = timedelta(minutes=15),
        authorizer: ApproverAuthorizer | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        if default_ttl <= timedelta(0):
            raise ValueError("approval TTL must be positive")
        self._repositories = repositories
        self._resumer = resumer
        self._clock = clock or (lambda: datetime.now(UTC))
        self._default_ttl = default_ttl
        self._authorizer = authorizer or OrganizationApproverAuthorizer()
        self._redactor = redactor or Redactor()
        self._sessions = SessionService(repositories, redactor=self._redactor)

    @property
    def repositories(self) -> RepositoryBundle:
        return self._repositories

    def prepare(
        self,
        request: ApprovalRequest,
        *,
        expires_at: datetime | None = None,
    ) -> PreparedApproval:
        """Create a deterministic hash and secret-free public interrupt snapshot."""
        resolved_expiry = _aware_utc(expires_at or (self._now() + self._default_ttl))
        request_hash = _request_hash(request, resolved_expiry)
        return PreparedApproval(
            request_hash=request_hash,
            organization_id=request.call.scope.organization_id,
            expires_at=resolved_expiry,
            target_scope=request.call.scope,
            public_payload={
                "call_id": self._safe_public_text(request.call.id),
                "tool_name": self._safe_public_text(request.call.name),
                "rule_id": self._safe_public_text(request.decision.rule_id),
                "risk": request.decision.risk.value,
                "expires_at": _utc_text(resolved_expiry),
            },
        )

    async def request(
        self,
        request: ApprovalRequest | PreparedApproval,
        *,
        run_id: str,
        operation_id: str | None,
        checkpoint: CheckpointBinding,
        expires_at: datetime | None = None,
    ) -> ApprovalRecord:
        """Persist one interrupt through the atomic batch implementation."""
        prepared = (
            request
            if isinstance(request, PreparedApproval)
            else self.prepare(request, expires_at=expires_at)
        )
        approvals = await self.request_batch(
            (
                ApprovalInterruption(
                    checkpoint=checkpoint,
                    prepared=prepared,
                ),
            ),
            run_id=run_id,
            operation_id=operation_id,
        )
        return approvals[0]

    async def request_batch(
        self,
        interruptions: Sequence[ApprovalInterruption],
        *,
        run_id: str,
        operation_id: str | None,
    ) -> tuple[ApprovalRecord, ...]:
        """Persist one atomic LangGraph interrupt batch in one generation."""
        if not interruptions:
            raise ValueError("approval interrupt batch must not be empty")
        normalized = tuple(
            ApprovalInterruption(
                checkpoint=CheckpointBinding.model_validate(item.checkpoint),
                prepared=item.prepared,
            )
            for item in interruptions
        )
        first_checkpoint = normalized[0].checkpoint
        if any(
            item.checkpoint.thread_id != first_checkpoint.thread_id
            or item.checkpoint.checkpoint_namespace != first_checkpoint.checkpoint_namespace
            for item in normalized
        ):
            raise ApprovalBindingMismatch(
                "one approval generation must share a checkpoint thread and namespace"
            )
        if len({item.checkpoint.interrupt_id for item in normalized}) != len(normalized):
            raise ApprovalBindingMismatch(
                "one approval generation cannot repeat an interrupt identifier"
            )

        async with self._repositories.transaction() as repositories:
            run = await repositories.runs.get_for_update(run_id)
            conversation = await repositories.conversations.get(run.conversation_id)
            if first_checkpoint.thread_id != run_id:
                raise ApprovalBindingMismatch("checkpoint thread does not match the run")
            if any(
                conversation.organization_id != item.prepared.organization_id for item in normalized
            ):
                raise ApprovalBindingMismatch(
                    "approval organization does not match the persisted run"
                )
            if operation_id is not None:
                operation = await repositories.operations.get(operation_id)
                if operation.run_id != run_id:
                    raise ApprovalBindingMismatch(
                        "approval operation does not match the persisted run"
                    )

            pending_generation = await repositories.approval_generations.find_pending(
                first_checkpoint.thread_id,
                first_checkpoint.checkpoint_namespace,
            )
            if pending_generation is not None:
                existing_batch = {
                    cast(str, item.interrupt_id): item
                    for item in await repositories.approvals.for_generation(pending_generation.id)
                }
                return await self._append_to_pending_generation(
                    repositories,
                    pending_generation,
                    existing_batch,
                    normalized,
                    run_id=run_id,
                    operation_id=operation_id,
                )

            generation = await repositories.approval_generations.add(
                ApprovalGenerationRecord.new(
                    run_id=run_id,
                    operation_id=operation_id,
                    organization_id=conversation.organization_id,
                    checkpoint_thread_id=first_checkpoint.thread_id,
                    checkpoint_namespace=first_checkpoint.checkpoint_namespace,
                )
            )
            return await self._append_to_pending_generation(
                repositories,
                generation,
                {},
                normalized,
                run_id=run_id,
                operation_id=operation_id,
            )

    async def _append_to_pending_generation(
        self,
        repositories: RepositoryBundle,
        generation: ApprovalGenerationRecord,
        existing: Mapping[str, ApprovalRecord],
        interruptions: Sequence[ApprovalInterruption],
        *,
        run_id: str,
        operation_id: str | None,
    ) -> tuple[ApprovalRecord, ...]:
        approvals: list[ApprovalRecord] = []
        for interruption in interruptions:
            checkpoint = interruption.checkpoint
            prepared = interruption.prepared
            current = existing.get(checkpoint.interrupt_id)
            if current is not None:
                if not _same_request(
                    current,
                    prepared,
                    run_id=run_id,
                    operation_id=operation_id,
                    checkpoint=checkpoint,
                ):
                    raise ApprovalBindingMismatch(
                        "checkpoint interrupt is already bound to another approval request"
                    )
                approvals.append(current)
                continue
            target_scope = prepared.target_scope or Scope(organization_id=prepared.organization_id)
            approval = ApprovalRecord.new(
                run_id=run_id,
                operation_id=operation_id,
                organization_id=prepared.organization_id,
                request_hash=prepared.request_hash,
                request_payload=cast(
                    Mapping[str, object], thaw_json_value(prepared.public_payload)
                ),
                expires_at=prepared.expires_at,
                checkpoint_thread_id=checkpoint.thread_id,
                checkpoint_namespace=checkpoint.checkpoint_namespace,
                interrupt_id=checkpoint.interrupt_id,
                generation_id=generation.id,
                generation_order=generation.generation_order,
                generation_status=generation.status,
                target_scope=target_scope,
            )
            await repositories.approvals.add(approval)
            await self._sessions.apply_agent_event_in_transaction(
                repositories,
                run_id,
                ApprovalNeeded(
                    request={
                        "approval_id": approval.id,
                        **approval.request_payload,
                    }
                ),
            )
            approvals.append(approval)
        return tuple(approvals)

    async def decide(
        self,
        approval_id: str,
        *,
        actor: Actor | ApprovalPrincipal,
        approved: bool,
        reason: str | None = None,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
    ) -> ApprovalRecord:
        """Decide once and let only the final decision claim and resume its generation."""
        principal = (
            actor if isinstance(actor, ApprovalPrincipal) else ApprovalPrincipal.from_actor(actor)
        )
        decided: ApprovalRecord | None = None
        generation: ApprovalGenerationRecord | None = None
        decisions: dict[str, ApprovalDecision] | None = None
        expired = False
        target_status = "approved" if approved else "rejected"
        async with self._repositories.transaction() as repositories:
            initial = await self._get(repositories, approval_id)
            await repositories.runs.get_for_update(initial.run_id)
            generation = await repositories.approval_generations.get_for_update(
                initial.generation_id
            )
            record = await self._get_for_update(repositories, approval_id)
            self._require_expected_binding(
                record,
                expected_run_id=expected_run_id,
                expected_operation_id=expected_operation_id,
            )
            if not self._authorizer.authorize(principal, record.target_scope):
                raise ApprovalUnauthorized("actor is not authorized to decide this approval")
            if generation.status != "pending" or record.status != "pending":
                raise ApprovalAlreadyDecided("approval generation is no longer pending")
            if record.expires_at is None or self._now() >= _aware_utc(record.expires_at):
                await repositories.approvals.update(record.with_status("expired"))
                await repositories.approval_generations.update(generation.with_expired())
                expired = True
            else:
                safe_reason = self._safe_decision_reason(reason) if reason is not None else None
                decided = record.with_decision(
                    status=target_status,
                    decision_payload={
                        "actor_id": self._safe_public_text(principal.id),
                        "approved": approved,
                        "reason": safe_reason,
                    },
                )
                await repositories.approvals.update(decided)
                batch = list(
                    await repositories.approvals.for_generation(
                        generation.id,
                        for_update=True,
                    )
                )
                batch = [decided if item.id == decided.id else item for item in batch]
                if any(item.status == "pending" for item in batch):
                    return decided

                claimed_at = self._now()
                claimed_batch: list[ApprovalRecord] = []
                for item in batch:
                    claimed = item.with_execution_claimed(claimed_at)
                    await repositories.approvals.update(claimed)
                    claimed_batch.append(claimed)
                generation = generation.with_claim(
                    owner=generation.resume_execution_key,
                    claimed_at=claimed_at,
                )
                await repositories.approval_generations.update(generation)
                decisions = {
                    cast(str, item.interrupt_id): _approval_decision(item) for item in claimed_batch
                }
                await self._sessions.apply_agent_event_in_transaction(
                    repositories,
                    record.run_id,
                    RunResumed(approval_id=record.id),
                )

        if expired:
            raise ApprovalExpired("approval has expired")
        if decided is None or generation is None:
            raise RuntimeError("approval decision did not reach a terminal state")
        if decisions is None:
            return decided
        binding = CheckpointBinding(
            thread_id=generation.checkpoint_thread_id,
            checkpoint_namespace=generation.checkpoint_namespace,
            interrupt_id=next(iter(decisions)),
        )
        async with self._repositories.resume_lock(decided.run_id):
            try:
                interruptions = await self._resumer.resume(binding, decisions)
                if interruptions:
                    await self.request_batch(
                        interruptions,
                        run_id=decided.run_id,
                        operation_id=decided.operation_id,
                    )
            except BaseException:
                await asyncio.shield(self._mark_generation_ambiguous(generation.id))
                raise
            async with self._repositories.transaction() as repositories:
                current_generation = await repositories.approval_generations.get_for_update(
                    generation.id
                )
                if current_generation.status != "claimed":
                    raise ApprovalAlreadyDecided("approval generation is no longer claimed")
                resumed_at = self._now()
                for current in await repositories.approvals.for_generation(
                    generation.id,
                    for_update=True,
                ):
                    await repositories.approvals.update(current.with_resumed(resumed_at))
                await repositories.approval_generations.update(
                    current_generation.with_completed(resumed_at)
                )
                return await self._get(repositories, approval_id)

    async def _mark_generation_ambiguous(self, generation_id: str) -> None:
        async with self._repositories.transaction() as repositories:
            generation = await repositories.approval_generations.get_for_update(generation_id)
            if generation.status == "claimed":
                await repositories.approval_generations.update(
                    generation.with_ambiguous(self._now())
                )

    async def _get(self, repositories: RepositoryBundle, approval_id: str) -> ApprovalRecord:
        try:
            return await repositories.approvals.get(approval_id)
        except (KeyError, ValueError) as exc:
            raise ApprovalNotFound("approval was not found") from exc

    async def is_valid_for(
        self,
        approval: str | ApprovalDecision,
        request: ApprovalRequest,
        *,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        """Revalidate every immutable byte-semantic input before execution."""
        approval_id = approval.approval_id if isinstance(approval, ApprovalDecision) else approval
        try:
            record = await self._repositories.approvals.get(approval_id)
            generation = await self._repositories.approval_generations.get(record.generation_id)
        except (KeyError, ValueError):
            return False
        if (
            record.status != "approved"
            or record.expires_at is None
            or generation.status != "claimed"
            or record.execution_claimed_at is None
        ):
            return False
        if self._now() >= _aware_utc(record.expires_at):
            return False
        if expected_run_id is not None and record.run_id != expected_run_id:
            return False
        if not isinstance(expected_operation_id, _Unset) and (
            record.operation_id != expected_operation_id
        ):
            return False
        if checkpoint is not None and not _record_matches_checkpoint(record, checkpoint):
            return False
        if isinstance(approval, ApprovalDecision) and not _decision_matches_record(
            approval,
            record,
            generation,
        ):
            return False
        hash_expiry = record.expires_at
        if expires_at is not None:
            resolved_expiry = _aware_utc(expires_at)
            if resolved_expiry != _aware_utc(record.expires_at):
                return False
            hash_expiry = resolved_expiry
        current_hash = _request_hash(request, _aware_utc(hash_expiry))
        return hmac.compare_digest(record.request_hash, current_hash)

    async def grant_for(
        self,
        approval: str | ApprovalDecision,
        request: ApprovalRequest,
        *,
        prepared: PreparedApproval | None = None,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
    ) -> ApprovalGrant:
        if not await self.is_valid_for(
            approval,
            request,
            expected_run_id=expected_run_id,
            expected_operation_id=expected_operation_id,
            checkpoint=checkpoint,
        ):
            raise ApprovalBindingMismatch("approval is not valid for the current tool call")
        approval_id = approval.approval_id if isinstance(approval, ApprovalDecision) else approval
        record = await self._repositories.approvals.get(approval_id)
        if isinstance(approval, ApprovalDecision):
            expected_prepared = prepared or self.prepare(
                request,
                expires_at=approval.expires_at,
            )
            if (
                expected_prepared.organization_id != approval.organization_id
                or expected_prepared.expires_at != approval.expires_at
                or not hmac.compare_digest(
                    expected_prepared.request_hash,
                    approval.request_hash,
                )
            ):
                raise ApprovalBindingMismatch(
                    "approval decision does not match the current prepared request"
                )
        return ApprovalGrant(
            approval_id=record.id,
            request_hash=record.request_hash,
            request=request,
            execution_key=record.execution_key,
        )

    async def denied_result(
        self,
        approval: str | ApprovalDecision,
        request: ApprovalRequest,
        *,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
    ) -> ToolResult:
        approval_id = approval.approval_id if isinstance(approval, ApprovalDecision) else approval
        record = await self._repositories.approvals.get(approval_id)
        generation = await self._repositories.approval_generations.get(record.generation_id)
        valid = (
            record.status == "rejected"
            and generation.status in {"claimed", "completed"}
            and record.execution_claimed_at is not None
            and record.expires_at is not None
            and self._now() < _aware_utc(record.expires_at)
            and hmac.compare_digest(
                record.request_hash,
                _request_hash(request, _aware_utc(record.expires_at)),
            )
            and (expected_run_id is None or record.run_id == expected_run_id)
            and (
                isinstance(expected_operation_id, _Unset)
                or record.operation_id == expected_operation_id
            )
            and (checkpoint is None or _record_matches_checkpoint(record, checkpoint))
            and (
                not isinstance(approval, ApprovalDecision)
                or _decision_matches_record(approval, record, generation)
            )
        )
        if not valid:
            raise ApprovalBindingMismatch("rejection is not valid for the current tool call")
        locale = await _run_locale(self._repositories, record.run_id)
        return ToolResult(
            status="denied",
            summary=tr("approvals.rejected_summary", locale),
            data={"approval_id": record.id},
            retryable=False,
            error_code="approval_rejected",
        )

    async def _get_for_update(
        self, repositories: RepositoryBundle, approval_id: str
    ) -> ApprovalRecord:
        try:
            return await repositories.approvals.get_for_update(approval_id)
        except (KeyError, ValueError) as exc:
            raise ApprovalNotFound("approval was not found") from exc

    def _require_expected_binding(
        self,
        record: ApprovalRecord,
        *,
        expected_run_id: str | None,
        expected_operation_id: str | None | _Unset,
    ) -> None:
        if expected_run_id is not None and record.run_id != expected_run_id:
            raise ApprovalBindingMismatch("approval does not belong to the expected run")
        if not isinstance(expected_operation_id, _Unset) and (
            record.operation_id != expected_operation_id
        ):
            raise ApprovalBindingMismatch("approval does not belong to the expected operation")

    def _safe_public_text(self, value: str) -> str:
        return _sanitize_text(
            self._redactor,
            value,
            max_bytes=_MAX_PUBLIC_TEXT_BYTES,
        )

    def _safe_decision_reason(self, value: str) -> str:
        return _sanitize_text(
            self._redactor,
            value,
            max_bytes=_MAX_DECISION_REASON_BYTES,
        )

    def _now(self) -> datetime:
        return _aware_utc(self._clock())


async def _run_locale(repositories: RepositoryBundle, run_id: str) -> str:
    """Resolve the persisted run locale for user-facing approval messages."""
    try:
        run = await repositories.runs.get(run_id)
    except (KeyError, LookupError, ValueError):
        return "en-US"
    return run.locale


def _request_hash(request: ApprovalRequest, expires_at: datetime) -> str:
    call = request.call
    payload = {
        "tool_name": call.name,
        "arguments": thaw_json_value(call.arguments),
        "scope": call.scope.model_dump(mode="json"),
        "actor": {
            "id": call.actor.id,
            "organization_id": call.actor.organization_id,
            "roles": sorted(call.actor.roles),
        },
        "policy_rule_id": request.decision.rule_id,
        "expires_at": _utc_text(expires_at),
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _same_request(
    record: ApprovalRecord,
    prepared: PreparedApproval,
    *,
    run_id: str,
    operation_id: str | None,
    checkpoint: CheckpointBinding,
) -> bool:
    return (
        record.run_id == run_id
        and record.operation_id == operation_id
        and record.organization_id == prepared.organization_id
        and record.expires_at == prepared.expires_at
        and record.target_scope
        == (prepared.target_scope or Scope(organization_id=prepared.organization_id))
        and hmac.compare_digest(record.request_hash, prepared.request_hash)
        and _record_matches_checkpoint(record, checkpoint)
    )


def _record_matches_checkpoint(record: ApprovalRecord, checkpoint: CheckpointBinding) -> bool:
    return (
        record.checkpoint_thread_id == checkpoint.thread_id
        and record.checkpoint_namespace == checkpoint.checkpoint_namespace
        and record.interrupt_id == checkpoint.interrupt_id
    )


def _checkpoint_binding(record: ApprovalRecord) -> CheckpointBinding:
    if record.checkpoint_thread_id is None or record.interrupt_id is None:
        raise ApprovalBindingMismatch("approval has no resumable checkpoint binding")
    return CheckpointBinding(
        thread_id=record.checkpoint_thread_id,
        checkpoint_namespace=record.checkpoint_namespace,
        interrupt_id=record.interrupt_id,
    )


def _approval_decision(record: ApprovalRecord) -> ApprovalDecision:
    if record.expires_at is None or record.organization_id is None:
        raise ApprovalBindingMismatch("approval has incomplete immutable binding")
    binding = _checkpoint_binding(record)
    return ApprovalDecision(
        approval_id=record.id,
        generation_id=record.generation_id,
        generation_order=record.generation_order,
        approved=record.status == "approved",
        reason=_persisted_decision_reason(record),
        request_hash=record.request_hash,
        expires_at=record.expires_at,
        organization_id=record.organization_id,
        run_id=record.run_id,
        operation_id=record.operation_id,
        checkpoint_thread_id=binding.thread_id,
        checkpoint_namespace=binding.checkpoint_namespace,
        interrupt_id=binding.interrupt_id,
        execution_key=record.execution_key,
    )


def _decision_matches_record(
    decision: ApprovalDecision,
    record: ApprovalRecord,
    generation: ApprovalGenerationRecord,
) -> bool:
    return (
        decision.approval_id == record.id
        and decision.generation_id == record.generation_id
        and decision.generation_order == generation.generation_order
        and decision.approved == (record.status == "approved")
        and decision.reason == _persisted_decision_reason(record)
        and hmac.compare_digest(decision.request_hash, record.request_hash)
        and record.expires_at is not None
        and decision.expires_at == _aware_utc(record.expires_at)
        and decision.organization_id == record.organization_id
        and decision.run_id == record.run_id
        and decision.operation_id == record.operation_id
        and decision.checkpoint_thread_id == record.checkpoint_thread_id
        and decision.checkpoint_namespace == record.checkpoint_namespace
        and decision.interrupt_id == record.interrupt_id
        and hmac.compare_digest(decision.execution_key, record.execution_key)
    )


def _persisted_decision_reason(record: ApprovalRecord) -> str | None:
    payload = record.decision_payload
    if payload is None:
        raise ApprovalBindingMismatch("decided approval has no persisted decision")
    expected_approved = record.status == "approved"
    if payload.get("approved") is not expected_approved:
        raise ApprovalBindingMismatch("persisted approval decision is inconsistent")
    reason = payload.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ApprovalBindingMismatch("persisted approval reason is invalid")
    return reason


def _sanitize_text(redactor: Redactor, value: str, *, max_bytes: int) -> str:
    redacted = json.loads(redactor.redact(value).text)
    if not isinstance(redacted, str):
        raise TypeError("redacted approval text must remain a string")
    bounded, _ = bound_text(redacted, max_bytes=max_bytes)
    return bounded


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("approval timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _utc_text(value: datetime) -> str:
    return _aware_utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_checkpoint_namespace(value: object) -> str:
    """Encode a checkpoint namespace as canonical, versioned, lossless JSON text."""
    path: list[str]
    if value is None or value == "":
        path = []
    elif isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            path = [value]
        else:
            if (
                isinstance(decoded, dict)
                and decoded.get("version") == 1
                and set(decoded) == {"path", "version"}
                and isinstance(decoded.get("path"), list)
                and all(isinstance(item, str) for item in decoded["path"])
            ):
                path = cast(list[str], decoded["path"])
            else:
                path = [value]
    elif isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        if not all(isinstance(item, str) for item in value):
            raise ValueError("checkpoint namespace path must contain strings")
        path = list(cast(Sequence[str], value))
    else:
        raise ValueError("checkpoint namespace must be text or a sequence of text segments")
    return json.dumps(
        {"path": path, "version": 1},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def checkpoint_namespace_path(value: str) -> tuple[str, ...]:
    canonical = canonical_checkpoint_namespace(value)
    decoded = json.loads(canonical)
    return tuple(cast(list[str], decoded["path"]))


def _role_claims(roles: frozenset[str], dimension: str) -> frozenset[str]:
    prefix = f"{dimension}:"
    return frozenset(
        role.removeprefix(prefix)
        for role in roles
        if role.startswith(prefix) and role != f"{dimension}:*"
    )


def _scope_dimension_allowed(
    target: str | None,
    allowed: frozenset[str],
    allow_all: bool,
) -> bool:
    return target is None or allow_all or target in allowed
