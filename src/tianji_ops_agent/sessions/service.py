"""Atomic session orchestration over the pure run reducer."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import cast

from tianji_ops_agent.agent.events import (
    AgentEvent,
    ApprovalNeeded,
    RunFinished,
    RunStarted,
    ToolCallCompleted,
    ToolCallProposed,
)
from tianji_ops_agent.agent.events import (
    RunFailed as AgentRunFailed,
)
from tianji_ops_agent.agent.events import (
    RunResumed as AgentRunResumed,
)
from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.domain.reducer import InvalidTransition, reduce_run
from tianji_ops_agent.domain.states import (
    ApprovalRequested,
    ConversationStatus,
    DomainEvent,
    ModelFinished,
    ModelStarted,
    MutationStarted,
    OperationClosed,
    OperationOutcome,
    OperationStatus,
    OperationToolCalled,
    RunCancelled,
    RunFailed,
    RunOutcome,
    RunResumed,
    RunSnapshot,
    RunStatus,
    VerificationInvalidated,
    VerificationStarted,
)
from tianji_ops_agent.evidence.bounds import JsonBounder, JsonBounds, bound_text, fit_json_bytes
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    OperationRecord,
    SessionRepositories,
)

_OPERATION_TOOL_NAMES = frozenset(
    {"resource_query", "telemetry_query", "change_query", "resource_change", "shell_run"}
)
_MUTATION_TOOL_NAMES = frozenset({"resource_change", "shell_run"})
_VERIFICATION_TOOL_NAMES = frozenset({"resource_query", "telemetry_query"})
_MAX_PERSISTED_INPUT_BYTES = 16_384
_MAX_EVENT_PAYLOAD_BYTES = 65_536
_MAX_EVENT_ITEMS = 512
_MAX_EVENT_MAPPING_ITEMS = 128
_MAX_EVENT_DEPTH = 8
_MAX_EVENT_STRING_BYTES = 8_192
_MAX_EVENT_ENVELOPE_STRING_BYTES = 512
_MAX_EVIDENCE_REFERENCES = 64
_MAX_EVIDENCE_REFERENCE_BYTES = 512
_PERSISTED_EVENT_ENVELOPE_FIELDS = frozenset(
    {"type", "run_id", "call_id", "tool_name", "outcome", "conversation_id"}
)


class SessionService:
    """Persist event history and derived snapshots in one database transaction."""

    def __init__(
        self,
        repositories: SessionRepositories,
        *,
        redactor: Redactor | None = None,
    ) -> None:
        self._repositories = repositories
        self._redactor = redactor or Redactor()

    @property
    def repositories(self) -> SessionRepositories:
        return self._repositories

    async def handle_input(
        self,
        *,
        conversation_id: str,
        input_text: str,
        locale: str = "en-US",
    ) -> AgentRunRecord:
        """Record one user input and create its queued AgentRun atomically."""
        return await self.create_run(
            conversation_id=conversation_id,
            input_text=input_text,
            locale=locale,
        )

    async def create_run(
        self,
        *,
        conversation_id: str,
        input_text: str,
        locale: str = "en-US",
    ) -> AgentRunRecord:
        async with self._repositories.transaction() as repositories:
            return await self.create_run_in_transaction(
                repositories,
                conversation_id=conversation_id,
                input_text=input_text,
                locale=locale,
            )

    async def create_run_in_transaction(
        self,
        repositories: SessionRepositories,
        *,
        conversation_id: str,
        input_text: str,
        locale: str = "en-US",
    ) -> AgentRunRecord:
        """Create one run using an existing transaction owned by a larger workflow."""
        safe_input = _sanitize_text(
            self._redactor,
            input_text,
            max_bytes=_MAX_PERSISTED_INPUT_BYTES,
        )
        run = AgentRunRecord.new(
            conversation_id=conversation_id,
            input_text=safe_input,
            locale=locale,
        )
        incoming = ApplicationEventRecord.new(
            aggregate_type="agent_run",
            aggregate_id=run.id,
            event_type="input_received",
            payload={"conversation_id": conversation_id, "input_text": safe_input},
        )
        await repositories.application_events.append(incoming)
        await repositories.conversations.get_for_update(conversation_id)
        await repositories.runs.add(run)
        await repositories.conversations.update_status(
            conversation_id, status=ConversationStatus.ACTIVE
        )
        return run

    async def apply_agent_event(self, run_id: str, event: AgentEvent) -> AgentRunRecord:
        """Append an AgentEvent, reduce it, and persist the resulting snapshots atomically."""
        async with self._repositories.transaction() as repositories:
            return await self.apply_agent_event_in_transaction(repositories, run_id, event)

    async def apply_agent_event_in_transaction(
        self,
        repositories: SessionRepositories,
        run_id: str,
        event: AgentEvent,
    ) -> AgentRunRecord:
        """Apply an AgentEvent inside a transaction owned by a larger workflow."""
        if isinstance(event, ApprovalNeeded) and event.persisted:
            current = await repositories.runs.get_for_update(run_id)
            if current.status is RunStatus.WAITING:
                return current
        incoming = ApplicationEventRecord.new(
            aggregate_type="agent_run",
            aggregate_id=run_id,
            event_type=event.type,
            payload=_event_payload(self._redactor, event),
        )
        current = await repositories.runs.get_for_update(run_id)
        await repositories.application_events.append(incoming)
        next_snapshot = _reduce_agent_event(
            current.snapshot,
            event,
            run_id=run_id,
        )
        if next_snapshot == current.snapshot:
            return current
        stored = await repositories.runs.update_snapshot(run_id, next_snapshot)
        await _sync_operation(repositories, current.snapshot, next_snapshot)
        if next_snapshot.status in {
            RunStatus.FINISHED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        }:
            await repositories.conversations.get_for_update(current.conversation_id)
            has_other_active_run = await repositories.runs.has_active_for_conversation(
                current.conversation_id,
                excluding_run_id=current.id,
            )
            if not has_other_active_run:
                await repositories.conversations.update_status(
                    current.conversation_id, ConversationStatus.IDLE
                )
        return stored

    async def close_operation(
        self,
        operation_id: str,
        *,
        outcome: str,
        evidence_references: tuple[str, ...] = (),
    ) -> OperationRecord:
        """Manually close one operation; Verified is reserved for the agent-event reducer."""
        operation_outcome = OperationOutcome(outcome)
        if operation_outcome is OperationOutcome.VERIFIED:
            raise InvalidTransition(
                "verified operation must be closed by a successful post-mutation "
                "verification ToolCallCompleted"
            )
        safe_evidence_references = tuple(
            _sanitize_text(
                self._redactor,
                reference,
                max_bytes=_MAX_EVIDENCE_REFERENCE_BYTES,
            )
            for reference in evidence_references[:_MAX_EVIDENCE_REFERENCES]
        )
        event = OperationClosed(
            outcome=operation_outcome,
            evidence_references=safe_evidence_references,
        )
        async with self._repositories.transaction() as repositories:
            operation = await repositories.operations.get(operation_id)
            run = await repositories.runs.get_for_update(operation.run_id)
            await repositories.application_events.append(
                ApplicationEventRecord.new(
                    aggregate_type="agent_run",
                    aggregate_id=run.id,
                    event_type="operation_closed",
                    payload=_domain_event_payload(self._redactor, event),
                )
            )
            next_snapshot = reduce_run(run.snapshot, event)
            await repositories.runs.update_snapshot(run.id, next_snapshot)
            next_operation_snapshot = next_snapshot.operation
            if next_operation_snapshot is None:
                raise InvalidTransition("operation disappeared while closing")
            stored = operation.with_snapshot(next_operation_snapshot)
            await repositories.operations.update(stored)
            return stored

    async def cancel_run(self, run_id: str) -> AgentRunRecord:
        """Persist cancellation and close any in-flight Operation inconclusively."""
        async with self._repositories.transaction() as repositories:
            current = await repositories.runs.get_for_update(run_id)
            if current.status in {
                RunStatus.FINISHED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
            }:
                return current
            next_snapshot = current.snapshot
            if (
                next_snapshot.operation is not None
                and next_snapshot.operation.status is not OperationStatus.CLOSED
            ):
                next_snapshot = reduce_run(
                    next_snapshot,
                    OperationClosed(outcome=OperationOutcome.INCONCLUSIVE),
                )
            next_snapshot = reduce_run(next_snapshot, RunCancelled())
            await repositories.application_events.append(
                ApplicationEventRecord.new(
                    aggregate_type="agent_run",
                    aggregate_id=run_id,
                    event_type="run_cancelled",
                    payload={"type": "run_cancelled", "run_id": run_id},
                )
            )
            stored = await repositories.runs.update_snapshot(run_id, next_snapshot)
            await _sync_operation(repositories, current.snapshot, next_snapshot)
            await repositories.conversations.get_for_update(current.conversation_id)
            if not await repositories.runs.has_active_for_conversation(
                current.conversation_id,
                excluding_run_id=current.id,
            ):
                await repositories.conversations.update_status(
                    current.conversation_id, ConversationStatus.IDLE
                )
            return stored


def _event_payload(redactor: Redactor, event: AgentEvent) -> Mapping[str, object]:
    payload = event.model_dump(mode="json", warnings="none", fallback=str)
    return _sanitize_payload(redactor, cast(Mapping[str, object], payload))


def _domain_event_payload(redactor: Redactor, event: DomainEvent) -> Mapping[str, object]:
    payload = event.model_dump(mode="json", warnings="none", fallback=str)
    return _sanitize_payload(redactor, cast(Mapping[str, object], payload))


def _sanitize_text(redactor: Redactor, value: str, *, max_bytes: int) -> str:
    redacted = json.loads(redactor.redact(value).text)
    if not isinstance(redacted, str):
        raise TypeError("redacted persisted text must remain a string")
    bounded, _ = bound_text(redacted, max_bytes=max_bytes)
    return bounded


def _sanitize_payload(redactor: Redactor, payload: Mapping[str, object]) -> Mapping[str, object]:
    raw_protected = _validated_event_envelope(payload)
    redacted = json.loads(redactor.redact(payload).text)
    if not isinstance(redacted, Mapping):
        raise TypeError("redacted application event payload must remain an object")
    bounder = JsonBounder(
        JsonBounds(
            max_total_items=_MAX_EVENT_ITEMS,
            max_mapping_items=_MAX_EVENT_MAPPING_ITEMS,
            max_depth=_MAX_EVENT_DEPTH,
            max_string_bytes=_MAX_EVENT_STRING_BYTES,
        )
    )
    protected = _validated_event_envelope(redacted)
    for key, value in raw_protected.items():
        if protected.get(key) != value:
            raise ValueError(f"event envelope field {key} cannot be changed by redaction")
    variable = {
        str(key): item
        for key, item in redacted.items()
        if str(key) not in _PERSISTED_EVENT_ENVELOPE_FIELDS
    }
    bounded = bounder.bound(variable)
    fitted = _fit_payload_with_protected_fields(protected, bounded)
    if not isinstance(fitted, Mapping):
        raise TypeError("bounded application event payload must remain an object")
    return {str(key): item for key, item in fitted.items()}


def _validated_event_envelope(payload: Mapping[str, object]) -> Mapping[str, object]:
    protected: dict[str, object] = {}
    for raw_key, value in payload.items():
        key = str(raw_key)
        if key not in _PERSISTED_EVENT_ENVELOPE_FIELDS:
            continue
        if isinstance(value, str):
            if len(value.encode("utf-8")) > _MAX_EVENT_ENVELOPE_STRING_BYTES:
                raise ValueError(f"event envelope field {key} exceeds the byte limit")
        elif value is not None:
            raise TypeError(f"event envelope field {key} must be a string or null")
        protected[key] = value
    return protected


def _fit_payload_with_protected_fields(
    protected: Mapping[str, object], variable: object
) -> Mapping[str, object]:
    protected_size = len(
        json.dumps(protected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    budget = max(2, _MAX_EVENT_PAYLOAD_BYTES - protected_size - 1)
    fitted_variable, _ = fit_json_bytes(variable, max_bytes=budget)
    if not isinstance(fitted_variable, Mapping):
        fitted_variable = {}
    combined = {**fitted_variable, **protected}
    serialized_size = _canonical_json_size(combined)
    if serialized_size <= _MAX_EVENT_PAYLOAD_BYTES:
        return combined
    fitted_variable, _ = fit_json_bytes(
        fitted_variable,
        max_bytes=max(2, budget - (serialized_size - _MAX_EVENT_PAYLOAD_BYTES)),
    )
    combined = {
        **(fitted_variable if isinstance(fitted_variable, Mapping) else {}),
        **protected,
    }
    if _canonical_json_size(combined) > _MAX_EVENT_PAYLOAD_BYTES:
        raise ValueError("application event payload exceeds the global byte limit")
    return combined


def _canonical_json_size(value: object) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )


def _reduce_agent_event(
    state: RunSnapshot,
    event: AgentEvent,
    *,
    run_id: str,
) -> RunSnapshot:
    if isinstance(event, RunStarted):
        if event.run_id != run_id:
            raise InvalidTransition("RunStarted ID does not match the persisted run")
        return reduce_run(state, ModelStarted())
    if isinstance(event, ToolCallProposed):
        if event.tool_name not in _OPERATION_TOOL_NAMES:
            return state
        if state.operation is not None:
            if (
                state.operation.status is OperationStatus.VERIFYING
                and event.tool_name in _MUTATION_TOOL_NAMES
            ):
                return reduce_run(state, VerificationInvalidated())
            if (
                state.operation.status
                in {OperationStatus.EXECUTING, OperationStatus.VERIFYING}
                and event.tool_name in _VERIFICATION_TOOL_NAMES
            ):
                return reduce_run(state, VerificationStarted(call_id=event.call_id))
            return state
        return reduce_run(state, OperationToolCalled(tool_name=event.tool_name))
    if isinstance(event, ToolCallCompleted):
        evidence_references = _verified_evidence_references(event.result)
        if (
            event.tool_name in _VERIFICATION_TOOL_NAMES
            and state.operation is not None
            and state.operation.status is OperationStatus.VERIFYING
            and event.call_id == state.operation.expected_verification_call_id
            and evidence_references
        ):
            return reduce_run(
                state,
                OperationClosed(
                    outcome=OperationOutcome.VERIFIED,
                    evidence_references=evidence_references,
                ),
            )
        if (
            event.tool_name in _MUTATION_TOOL_NAMES
            and _tool_result_status(event.result) == "success"
        ):
            if state.operation is None or state.operation.status is OperationStatus.EXECUTING:
                return state
            return reduce_run(state, MutationStarted())
        return state
    if isinstance(event, ApprovalNeeded):
        if state.status is RunStatus.WAITING:
            return state
        return reduce_run(state, ApprovalRequested())
    if isinstance(event, AgentRunResumed):
        return reduce_run(state, RunResumed())
    if isinstance(event, RunFinished):
        next_state = state
        if state.operation is not None and state.operation.status is not OperationStatus.CLOSED:
            operation_outcome = _terminal_operation_outcome(state.operation.status, event.outcome)
            next_state = reduce_run(next_state, OperationClosed(outcome=operation_outcome))
        run_outcome = RunOutcome.RESPONDED if event.outcome == "responded" else RunOutcome.COMPLETED
        return reduce_run(next_state, ModelFinished(outcome=run_outcome))
    if isinstance(event, AgentRunFailed):
        next_state = state
        if next_state.status is RunStatus.WAITING:
            next_state = reduce_run(next_state, RunResumed())
        if state.operation is not None and state.operation.status is not OperationStatus.CLOSED:
            next_state = reduce_run(
                next_state,
                OperationClosed(outcome=OperationOutcome.INCONCLUSIVE),
            )
        return reduce_run(next_state, RunFailed())
    return state


def _terminal_operation_outcome(status: OperationStatus, run_outcome: str) -> OperationOutcome:
    if run_outcome == "escalated":
        return OperationOutcome.ESCALATED
    if run_outcome == "inconclusive" or status is OperationStatus.VERIFYING:
        return OperationOutcome.INCONCLUSIVE
    if status is OperationStatus.EXECUTING:
        return OperationOutcome.EXECUTED
    return OperationOutcome.INVESTIGATED


def _tool_result_status(result: object) -> str | None:
    value = _tool_result_mapping(result)
    if value is None:
        return None
    status = value.get("status")
    return status if isinstance(status, str) else None


def _verified_evidence_references(result: object) -> tuple[str, ...]:
    """Return only canonical evidence URIs from a successful ToolResult."""
    if isinstance(result, ToolResult):
        tool_result = result
    else:
        value = _tool_result_mapping(result)
        if value is None:
            return ()
        try:
            tool_result = ToolResult.model_validate(value)
        except ValueError:
            return ()
    if tool_result.status != "success":
        return ()
    return tuple(reference.uri for reference in tool_result.evidence_refs)


def _tool_result_mapping(result: object) -> Mapping[str, object] | None:
    value = result
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else None


async def _sync_operation(
    repositories: SessionRepositories,
    previous: RunSnapshot,
    current: RunSnapshot,
) -> None:
    if current.operation is None:
        return
    stored = await repositories.operations.for_run(current.id)
    if stored is None:
        await repositories.operations.add(
            OperationRecord.new(run_id=current.id, snapshot=current.operation)
        )
        return
    if previous.operation != current.operation:
        await repositories.operations.update(stored.with_snapshot(current.operation))
