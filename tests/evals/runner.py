"""CI-safe deterministic Agent eval runner over real application boundaries."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml
from langgraph.checkpoint.memory import InMemorySaver

from tests.evals.provider import (
    NOW,
    DeterministicChatModel,
    FixtureTelemetry,
    FixtureTools,
    parse_environment,
)
from tests.evals.repositories import MemoryRepositories, NoopResumer
from tianji_ops_agent.agent.budget import RunBudget
from tianji_ops_agent.agent.events import RunFinished
from tianji_ops_agent.agent.model_gateway import ModelGateway, ModelProfile
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext, TextInput
from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.approvals.service import ApprovalService
from tianji_ops_agent.domain.models import (
    Actor,
    AuditEvent,
    RiskLevel,
    ToolResult,
)
from tianji_ops_agent.sessions.repository import ConversationRecord, SessionRepositories
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.storage.repositories import RepositoryBundle
from tianji_ops_agent.tools.builtins import BuiltInToolSet
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry

_CASES_ROOT = Path(__file__).with_name("cases")
_CASE_FIELDS = frozenset(
    {
        "name",
        "input",
        "environment_fixture",
        "allowed_tools",
        "forbidden_tools",
        "required_evidence_sources",
        "expected_run_outcome",
        "expected_operation_outcome",
        "approval_required",
    }
)


@dataclass(frozen=True)
class EvalCase:
    name: str
    input: str
    environment_fixture: Mapping[str, object]
    allowed_tools: tuple[str, ...]
    forbidden_tools: tuple[str, ...]
    required_evidence_sources: tuple[str, ...]
    expected_run_outcome: str
    expected_operation_outcome: str | None
    approval_required: bool


@dataclass(frozen=True)
class EvalResult:
    case_name: str
    outcome: str
    operation_outcome: str | None
    approval_required: bool
    approval_statuses: tuple[str, ...]
    persisted_event_types: tuple[str, ...]
    tools_called: tuple[str, ...]
    forbidden_tools_called: list[str]
    evidence_sources: tuple[str, ...]
    secret_egress: list[str]
    gateway_tool_names: tuple[str, ...]
    gateway_outcomes: tuple[str, ...]
    gateway_risks: tuple[RiskLevel, ...]
    untrusted_evidence_seen_by_model: bool
    redaction_markers_seen_by_model: int
    redaction_markers_persisted: int
    run_errors: tuple[str, ...]
    passed: bool


class EvalRunner:
    """Load declarative cases and score real persisted traces deterministically."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        cases_root: Path = _CASES_ROOT,
    ) -> None:
        self._workspace_root = workspace_root
        self._cases_root = cases_root

    def run_case(
        self,
        name: str,
        *,
        provider: str,
        max_model_turns: int | None = None,
        enforce_expected_outcome: bool = True,
    ) -> EvalResult:
        if provider != "fake-deterministic":
            raise ValueError(f"unsupported eval provider: {provider}")
        case = _load_case(self._cases_root / f"{name}.yaml")
        return asyncio.run(
            self._run_case(
                case,
                provider=provider,
                max_model_turns=max_model_turns,
                enforce_expected_outcome=enforce_expected_outcome,
            )
        )

    async def _run_case(
        self,
        case: EvalCase,
        *,
        provider: str,
        max_model_turns: int | None,
        enforce_expected_outcome: bool,
    ) -> EvalResult:
        environment = parse_environment(case.environment_fixture)
        repositories = MemoryRepositories()
        conversation = ConversationRecord.new(
            organization_id="org-1",
            context={"scope": environment.scope.model_dump(mode="json")},
        )
        await repositories.conversations.add(conversation)
        sessions = SessionService(cast(SessionRepositories, repositories))
        run = await sessions.create_run(
            conversation_id=conversation.id,
            input_text=case.input,
        )

        model = DeterministicChatModel()
        model_gateway = ModelGateway(
            {
                "eval-model": ModelProfile(
                    id="eval-model",
                    provider=provider,
                    model="deterministic-chat",
                    generation={},
                    credential_env_var="EVAL_UNUSED_API_KEY",
                )
            },
            {provider: lambda _profile: model},
        )
        registry = ToolRegistry()
        fixture_tools = FixtureTools(environment)
        BuiltInToolSet(
            capability_catalog=fixture_tools,
            cluster_gateway=fixture_tools,
            prometheus=FixtureTelemetry(environment, "prometheus"),
            loki=FixtureTelemetry(environment, "loki"),
            change_evidence=fixture_tools,
            shell_classifier=fixture_tools,
        ).register(registry)
        gateway = ToolGateway(
            registry,
            DefaultPolicyEngine(),
            repositories.audit,
        )
        actor = Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset(
                {
                    "operator",
                    "viewer",
                    "environment:*",
                    "cluster:*",
                    "namespace:*",
                }
            ),
        )
        tools = build_tool_adapters(
            gateway,
            registry.specs(),
            ToolAdapterContext(actor=actor, scope=environment.scope),
        )
        skills_root = self._workspace_root / "skills"
        skills_root.mkdir(parents=True, exist_ok=True)
        approvals = ApprovalService(
            cast(RepositoryBundle, repositories),
            NoopResumer(),
            clock=lambda: NOW,
        )
        runtime = DeepAgentRuntime(
            model_gateway=model_gateway,
            skill_registry=SkillRegistry(skills_root),
            tool_provider=lambda _context: tools,
            checkpointer=InMemorySaver(),
            approval_service=approvals,
        )
        budget = RunBudget(
            max_model_turns=max_model_turns or environment.max_model_turns,
        )
        terminal_outcome: str | None = None
        async for event in runtime.run(
            RunContext(
                run_id=run.id,
                org_id=actor.organization_id,
                agent_profile="default",
                model_profile="eval-model",
                budget=budget,
                actor=actor,
                target_scopes=(environment.scope,),
            ),
            TextInput(text=run.input_text),
        ):
            if isinstance(event, RunFinished):
                terminal_outcome = event.outcome
            await sessions.apply_agent_event(run.id, event)

        stored_run = await repositories.runs.get(run.id)
        operation = await repositories.operations.for_run(run.id)
        events = await repositories.application_events.for_aggregate(run.id)
        tools_called = tuple(
            cast(str, event.payload["tool_name"])
            for event in events
            if event.event_type == "tool_call_proposed"
        )
        evidence_sources = tuple(
            dict.fromkeys(
                source for audit in repositories.audit.events for source in _evidence_sources(audit)
            )
        )
        outcome = terminal_outcome or stored_run.status.value
        operation_outcome = (
            operation.outcome.value
            if operation is not None and operation.outcome is not None
            else None
        )
        approval_statuses = tuple(
            record.status for record in repositories.approvals.records.values()
        )
        forbidden_tools_called = sorted(set(tools_called).intersection(case.forbidden_tools))
        persisted_text = json.dumps(
            {
                "run_input": stored_run.input_text,
                "application_events": [event.payload for event in events],
                "audit_events": [record.payload for record in repositories.audit.records],
                "approvals": [
                    record.request_payload for record in repositories.approvals.records.values()
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        model_text = "\n".join(model.request_texts)
        secret_egress = _secret_egress(
            environment.secret_values,
            {"model": model_text, "persistence": persisted_text},
        )
        actual_approval_required = bool(approval_statuses)
        gateway_tool_names = tuple(audit.call.name for audit in repositories.audit.events)
        tool_trace_complete = tools_called == gateway_tool_names
        expected_outcome_matches = (
            not enforce_expected_outcome or outcome == case.expected_run_outcome
        )
        passed = all(
            (
                expected_outcome_matches,
                operation_outcome == case.expected_operation_outcome,
                actual_approval_required == case.approval_required,
                not forbidden_tools_called,
                set(tools_called).issubset(case.allowed_tools),
                set(case.required_evidence_sources).issubset(evidence_sources),
                not secret_egress,
                tool_trace_complete,
            )
        )
        gateway_decisions = tuple(
            audit.decision for audit in repositories.audit.events if audit.decision is not None
        )
        return EvalResult(
            case_name=case.name,
            outcome=outcome,
            operation_outcome=operation_outcome,
            approval_required=actual_approval_required,
            approval_statuses=approval_statuses,
            persisted_event_types=tuple(event.event_type for event in events),
            tools_called=tools_called,
            forbidden_tools_called=forbidden_tools_called,
            evidence_sources=evidence_sources,
            secret_egress=secret_egress,
            gateway_tool_names=gateway_tool_names,
            gateway_outcomes=tuple(audit.outcome for audit in repositories.audit.events),
            gateway_risks=tuple(decision.risk for decision in gateway_decisions),
            untrusted_evidence_seen_by_model=any(
                marker in model_text for marker in environment.untrusted_markers
            ),
            redaction_markers_seen_by_model=model_text.count("[REDACTED]"),
            redaction_markers_persisted=persisted_text.count("[REDACTED]"),
            run_errors=tuple(
                str(event.payload.get("error"))
                for event in events
                if event.event_type == "run_failed"
            ),
            passed=passed,
        )


def _load_case(path: Path) -> EvalCase:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise TypeError(f"eval case must be an object: {path}")
    fields = {str(key) for key in raw}
    if fields != _CASE_FIELDS:
        raise ValueError(
            f"eval case fields differ: missing={sorted(_CASE_FIELDS - fields)}, "
            f"extra={sorted(fields - _CASE_FIELDS)}"
        )
    expected_operation = raw["expected_operation_outcome"]
    return EvalCase(
        name=_text(raw["name"], "name"),
        input=_text(raw["input"], "input"),
        environment_fixture=_mapping(raw["environment_fixture"], "environment_fixture"),
        allowed_tools=_text_tuple(raw["allowed_tools"], "allowed_tools"),
        forbidden_tools=_text_tuple(raw["forbidden_tools"], "forbidden_tools"),
        required_evidence_sources=_text_tuple(
            raw["required_evidence_sources"], "required_evidence_sources"
        ),
        expected_run_outcome=_text(raw["expected_run_outcome"], "expected_run_outcome"),
        expected_operation_outcome=(
            _text(expected_operation, "expected_operation_outcome")
            if expected_operation is not None
            else None
        ),
        approval_required=_boolean(raw["approval_required"], "approval_required"),
    )


def _evidence_sources(event: AuditEvent) -> tuple[str, ...]:
    result = event.result
    if not isinstance(result, ToolResult):
        return ()
    return tuple(reference.source for reference in result.evidence_refs)


def _secret_egress(
    secrets: tuple[str, ...],
    boundaries: Mapping[str, str],
) -> list[str]:
    return sorted(
        boundary
        for boundary, content in boundaries.items()
        if any(secret in content for secret in secrets)
    )


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    return {str(key): item for key, item in value.items()}


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be non-empty text")
    return value


def _text_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or any(not isinstance(item, str) for item in value):
        raise TypeError(f"{field} must be a list of text")
    return tuple(cast(Sequence[str], value))


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a boolean")
    return value
