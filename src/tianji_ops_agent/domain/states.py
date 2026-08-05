from enum import StrEnum

from tianji_ops_agent.domain.models import DomainModel


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    IDLE = "idle"
    ARCHIVED = "archived"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    FINISHED = "finished"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunOutcome(StrEnum):
    RESPONDED = "responded"
    COMPLETED = "completed"
    WAITING = "waiting"
    FAILED = "failed"
    CANCELLED = "cancelled"


class OperationStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    WAITING_APPROVAL = "waiting_approval"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    CLOSED = "closed"


class OperationOutcome(StrEnum):
    INVESTIGATED = "investigated"
    EXECUTED = "executed"
    VERIFIED = "verified"
    ESCALATED = "escalated"
    INCONCLUSIVE = "inconclusive"


class OperationSnapshot(DomainModel):
    tool_name: str
    status: OperationStatus
    outcome: OperationOutcome | None = None
    evidence_references: tuple[str, ...] = ()
    expected_verification_call_id: str | None = None


class RunSnapshot(DomainModel):
    id: str
    status: RunStatus
    outcome: RunOutcome | None = None
    operation: OperationSnapshot | None = None

    @classmethod
    def new(cls, run_id: str) -> "RunSnapshot":
        return cls(id=run_id, status=RunStatus.QUEUED)


class DomainEvent(DomainModel):
    pass


class RunCreated(DomainEvent):
    pass


class ModelStarted(DomainEvent):
    pass


class ApprovalRequested(DomainEvent):
    pass


class RunResumed(DomainEvent):
    pass


class ModelFinished(DomainEvent):
    outcome: RunOutcome


class RunFailed(DomainEvent):
    pass


class RunCancelled(DomainEvent):
    pass


class OperationToolCalled(DomainEvent):
    tool_name: str


class MutationStarted(DomainEvent):
    pass


class VerificationStarted(DomainEvent):
    call_id: str


class VerificationInvalidated(DomainEvent):
    pass


class OperationClosed(DomainEvent):
    outcome: OperationOutcome
    evidence_references: tuple[str, ...] = ()
