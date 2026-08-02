"""Framework-neutral immutable approval lifecycle and resume orchestration."""

from __future__ import annotations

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
    SnapshotModel,
    ToolResult,
    freeze_json_mapping,
    thaw_json_value,
)
from tianji_ops_agent.evidence.bounds import bound_text
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.repositories import (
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
    checkpoint_namespace: str = Field(default="", max_length=512)
    interrupt_id: str = Field(min_length=1, max_length=512)


class PreparedApproval(SnapshotModel):
    """Secret-free immutable snapshot safe to place in an interrupt/checkpoint."""

    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    organization_id: str
    expires_at: datetime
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
    approved: bool
    reason: str | None = None


class ApprovalGrant(SnapshotModel):
    """In-memory grant passed only across the governed Agent tool boundary."""

    approval_id: str
    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    request: ApprovalRequest


class ApprovalInterruption(SnapshotModel):
    """A fresh approval pause returned by a resumed framework checkpoint."""

    checkpoint: CheckpointBinding
    prepared: PreparedApproval


class ApprovalResumer(Protocol):
    async def resume(
        self,
        binding: CheckpointBinding,
        decision: ApprovalDecision,
    ) -> Sequence[ApprovalInterruption] | None: ...


class ApproverAuthorizer(Protocol):
    def authorize(self, actor: Actor, organization_id: str) -> bool: ...


class OrganizationApproverAuthorizer:
    """Require same-organization operator/admin approval authority."""

    def authorize(self, actor: Actor, organization_id: str) -> bool:
        return actor.organization_id == organization_id and bool(
            actor.roles.intersection({"operator", "admin", "approver"})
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
        """Persist ApprovalNeeded and its run transition in one transaction."""
        prepared = (
            request
            if isinstance(request, PreparedApproval)
            else self.prepare(request, expires_at=expires_at)
        )
        async with self._repositories.transaction() as repositories:
            run = await repositories.runs.get_for_update(run_id)
            conversation = await repositories.conversations.get(run.conversation_id)
            if conversation.organization_id != prepared.organization_id:
                raise ApprovalBindingMismatch(
                    "approval organization does not match the persisted run"
                )
            if checkpoint.thread_id != run_id:
                raise ApprovalBindingMismatch("checkpoint thread does not match the run")
            if operation_id is not None:
                operation = await repositories.operations.get(operation_id)
                if operation.run_id != run_id:
                    raise ApprovalBindingMismatch(
                        "approval operation does not match the persisted run"
                    )

            # The run row serializes checkpoint replay for this thread. Looking up
            # after acquiring it closes the otherwise racy find-then-insert window.
            existing = await repositories.approvals.find_by_checkpoint_binding(
                checkpoint.thread_id,
                checkpoint.checkpoint_namespace,
                checkpoint.interrupt_id,
            )
            if existing is not None:
                if _same_request(
                    existing,
                    prepared,
                    run_id=run_id,
                    operation_id=operation_id,
                    checkpoint=checkpoint,
                ):
                    return existing
                if existing.status == "pending":
                    raise ApprovalBindingMismatch(
                        "checkpoint interrupt is already bound to another approval request"
                    )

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
            )
            await repositories.approvals.add(approval)
            event_payload = {
                "approval_id": approval.id,
                **approval.request_payload,
            }
            await self._sessions.apply_agent_event_in_transaction(
                repositories,
                run_id,
                ApprovalNeeded(request=event_payload),
            )
            return approval

    async def decide(
        self,
        approval_id: str,
        *,
        actor: Actor,
        approved: bool,
        reason: str | None = None,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
    ) -> ApprovalRecord:
        """Durably decide once, resume its bound interrupt, and persist any fresh pause."""
        expired = False
        decided: ApprovalRecord | None = None
        decision: ApprovalDecision | None = None
        binding: CheckpointBinding | None = None
        target_status = "approved" if approved else "rejected"
        async with self._repositories.transaction() as repositories:
            record = await self._get_for_update(repositories, approval_id)
            # Different approval rows for one run may be decided concurrently.
            # Serialize their pending-count transition on the shared run row.
            await repositories.runs.get_for_update(record.run_id)
            self._require_expected_binding(
                record,
                expected_run_id=expected_run_id,
                expected_operation_id=expected_operation_id,
            )
            organization_id = record.organization_id
            if organization_id is None or not self._authorizer.authorize(actor, organization_id):
                raise ApprovalUnauthorized("actor is not authorized to decide this approval")
            if record.status != "pending":
                if record.status != target_status or record.resumed_at is not None:
                    raise ApprovalAlreadyDecided("approval decision is no longer pending")
                if record.expires_at is None or self._now() >= _aware_utc(record.expires_at):
                    raise ApprovalExpired("approval has expired before resume recovery")
                decided = record
                decision = ApprovalDecision(
                    approval_id=record.id,
                    approved=approved,
                    reason=_persisted_decision_reason(record),
                )
                binding = _checkpoint_binding(record)
            elif record.expires_at is None or self._now() >= _aware_utc(record.expires_at):
                await repositories.approvals.update(record.with_status("expired"))
                expired = True
            else:
                safe_reason = self._safe_decision_reason(reason) if reason is not None else None
                decision = ApprovalDecision(
                    approval_id=record.id,
                    approved=approved,
                    reason=safe_reason,
                )
                binding = _checkpoint_binding(record)
                decided = record.with_decision(
                    status=target_status,
                    decision_payload={
                        "actor_id": self._safe_public_text(actor.id),
                        "approved": approved,
                        "reason": safe_reason,
                    },
                )
                await repositories.approvals.update(decided)
                has_other_pending = await repositories.approvals.has_pending_for_run(
                    record.run_id,
                    excluding_approval_id=record.id,
                )
                if not has_other_pending:
                    await self._sessions.apply_agent_event_in_transaction(
                        repositories,
                        record.run_id,
                        RunResumed(approval_id=record.id),
                    )
        if expired:
            raise ApprovalExpired("approval has expired")
        if decided is None or decision is None or binding is None:
            raise RuntimeError("approval decision did not reach a terminal state")
        async with self._repositories.resume_lock(decided.run_id):
            async with self._repositories.transaction() as repositories:
                current = await self._get_for_update(repositories, approval_id)
                if current.status != decided.status:
                    raise ApprovalBindingMismatch(
                        "approval status changed while its checkpoint was resuming"
                    )
                if current.resumed_at is not None:
                    raise ApprovalAlreadyDecided("approval checkpoint was already resumed")
            interruptions = await self._resumer.resume(binding, decision)
            for interruption in interruptions or ():
                await self.request(
                    interruption.prepared,
                    run_id=decided.run_id,
                    operation_id=decided.operation_id,
                    checkpoint=interruption.checkpoint,
                )
            async with self._repositories.transaction() as repositories:
                current = await self._get_for_update(repositories, approval_id)
                if current.status != decided.status:
                    raise ApprovalBindingMismatch(
                        "approval status changed while its checkpoint was resuming"
                    )
                if current.resumed_at is None:
                    current = current.with_resumed(self._now())
                    await repositories.approvals.update(current)
                return current

    async def is_valid_for(
        self,
        approval_id: str,
        request: ApprovalRequest,
        *,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        """Revalidate every immutable byte-semantic input before execution."""
        try:
            record = await self._repositories.approvals.get(approval_id)
        except (KeyError, ValueError):
            return False
        if record.status != "approved" or record.expires_at is None:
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
        approval_id: str,
        request: ApprovalRequest,
        *,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
    ) -> ApprovalGrant:
        if not await self.is_valid_for(
            approval_id,
            request,
            expected_run_id=expected_run_id,
            expected_operation_id=expected_operation_id,
            checkpoint=checkpoint,
        ):
            raise ApprovalBindingMismatch("approval is not valid for the current tool call")
        record = await self._repositories.approvals.get(approval_id)
        return ApprovalGrant(
            approval_id=record.id,
            request_hash=record.request_hash,
            request=request,
        )

    async def denied_result(
        self,
        approval_id: str,
        request: ApprovalRequest,
        *,
        expected_run_id: str | None = None,
        expected_operation_id: str | None | _Unset = _UNSET,
        checkpoint: CheckpointBinding | None = None,
    ) -> ToolResult:
        record = await self._repositories.approvals.get(approval_id)
        valid = (
            record.status == "rejected"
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
        )
        if not valid:
            raise ApprovalBindingMismatch("rejection is not valid for the current tool call")
        return ToolResult(
            status="denied",
            summary="The requested operation was rejected by an authorized approver.",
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
