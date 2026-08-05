"""Provider-neutral environment parsing and deterministic tool boundaries."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from tianji_ops_agent.domain.models import Actor, EvidenceRef, Scope, ToolCall, ToolResult
from tianji_ops_agent.tools.builtins import ShellClassification

NOW = datetime(2026, 8, 4, tzinfo=UTC)


@dataclass(frozen=True)
class EvalEnvironment:
    scope: Scope
    tool_results: Mapping[str, Mapping[str, object]]
    secret_values: tuple[str, ...]
    untrusted_markers: tuple[str, ...]
    max_model_turns: int


def parse_environment(raw: Mapping[str, object]) -> EvalEnvironment:
    scope_values = _mapping(raw.get("scope"), "environment_fixture.scope")
    scope = Scope(
        organization_id="org-1",
        environment=_optional_text(scope_values.get("environment")),
        cluster=_optional_text(scope_values.get("cluster")),
        namespaces=_text_tuple(scope_values.get("namespaces", ()), "scope.namespaces"),
    )
    raw_results = _mapping(raw.get("tool_results", {}), "environment_fixture.tool_results")
    results = {
        str(name): _mapping(value, f"tool_results.{name}") for name, value in raw_results.items()
    }
    max_model_turns = raw.get("max_model_turns", 3)
    if not isinstance(max_model_turns, int) or isinstance(max_model_turns, bool):
        raise TypeError("environment_fixture.max_model_turns must be an integer")
    return EvalEnvironment(
        scope=scope,
        tool_results=results,
        secret_values=_text_tuple(raw.get("secret_values", ()), "secret_values"),
        untrusted_markers=_text_tuple(raw.get("untrusted_markers", ()), "untrusted_markers"),
        max_model_turns=max_model_turns,
    )


class FixtureTools:
    """Specific external tool fixtures behind the real built-in and gateway boundaries."""

    def __init__(self, environment: EvalEnvironment) -> None:
        self._environment = environment

    async def discover(self, *, actor: Actor, scope: Scope) -> ToolResult:
        del actor, scope
        return self._result("discover")

    async def execute(
        self,
        cluster_id: str,
        call: ToolCall,
        *,
        locale: str = "en-US",
    ) -> ToolResult:
        del cluster_id, locale
        return self._result(call.name)

    async def search(
        self,
        *,
        cluster: str,
        workload: str,
        start: str,
        end: str,
    ) -> ToolResult:
        del cluster, workload, start, end
        return self._result("change_query")

    def classify(
        self,
        *,
        command: tuple[str, ...],
        script_sha256: str | None,
    ) -> ShellClassification:
        del command, script_sha256
        return ShellClassification.UNKNOWN

    def _result(self, tool_name: str) -> ToolResult:
        fixture = self._environment.tool_results.get(tool_name)
        if fixture is None:
            return ToolResult.failed(
                error_code="eval_fixture_missing",
                retryable=False,
                summary="No deterministic result was declared for this tool.",
            )
        return _tool_result(fixture)


class FixtureTelemetry:
    def __init__(self, environment: EvalEnvironment, source: str) -> None:
        self._environment = environment
        self._source = source

    async def query(self, *, expression: str, start: str, end: str) -> ToolResult:
        del expression, start, end
        fixture = self._environment.tool_results.get("telemetry_query")
        if fixture is None or fixture.get("source") != self._source:
            return ToolResult.failed(
                error_code="eval_fixture_missing",
                retryable=False,
                summary="No deterministic telemetry result was declared for this source.",
            )
        return _tool_result(fixture)


def _tool_result(fixture: Mapping[str, object]) -> ToolResult:
    status = _text(fixture.get("status", "success"), "tool result status")
    summary = _text(fixture.get("summary", "fixture result"), "tool result summary")
    data = _mapping(fixture.get("data", {}), "tool result data")
    evidence_sources = _text_tuple(fixture.get("evidence_sources", ()), "evidence_sources")
    evidence_refs = tuple(
        EvidenceRef(
            uri=f"evidence://eval/{source}-1",
            source=cast(Any, source),
            captured_at=NOW,
            content_sha256="0" * 64,
            redaction_version="eval-v1",
        )
        for source in evidence_sources
    )
    return ToolResult(
        status=cast(Any, status),
        summary=summary,
        data=data,
        evidence_refs=evidence_refs,
        retryable=False,
        error_code=_optional_text(fixture.get("error_code")),
    )


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    return {str(key): item for key, item in value.items()}


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be non-empty text")
    return value


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _text_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or any(not isinstance(item, str) for item in value):
        raise TypeError(f"{field} must be a list of text")
    return tuple(cast(Sequence[str], value))
