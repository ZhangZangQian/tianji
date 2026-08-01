from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from pydantic import Field

from tianji_ops_agent.agent.budget import RunBudget
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.prompts import build_system_prompt
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext, TextInput
from tianji_ops_agent.domain.states import OperationSnapshot, OperationStatus
from tianji_ops_agent.skills.registry import SkillRegistry


class CapturingChatModel(BaseChatModel):
    responses: Iterator[str | AIMessage]
    request_texts: list[str] = Field(default_factory=list)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        response = next(self.responses)
        message = AIMessage(content=response) if isinstance(response, str) else response
        return ChatResult(generations=[ChatGeneration(message=message)])

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        del tools, tool_choice, kwargs
        return self

    @property
    def _llm_type(self) -> str:
        return "capturing-fake"


class FakeModelGateway(ModelGateway):
    def __init__(self, model: BaseChatModel) -> None:
        self._model = model

    def get_model(self, profile_id: str) -> BaseChatModel:
        assert profile_id == "test-model"
        return self._model


def _run_context(run_id: str, operation: OperationSnapshot | None = None) -> RunContext:
    return RunContext(
        run_id=run_id,
        org_id="org-1",
        agent_profile="triage",
        model_profile="test-model",
        operation=operation,
    )


def _runtime(
    model: CapturingChatModel,
    tmp_path: Path,
    *,
    tools: Sequence[Any] = (),
) -> DeepAgentRuntime:
    return DeepAgentRuntime(
        model_gateway=FakeModelGateway(model),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: tools,
        checkpointer=None,
    )


async def test_plain_chat_streams_response_without_operation(tmp_path: Path) -> None:
    """Would fail if ordinary chat created an Operation or leaked framework stream types."""
    model = CapturingChatModel(responses=iter(("Hello back",)))
    events = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-1"), TextInput(text="hello")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "message_delta",
        "run_finished",
    ]
    assert events[1].model_dump() == {"type": "message_delta", "text": "Hello back"}
    assert not any(event.type == "operation_created" for event in events)


async def test_model_middleware_redacts_user_evidence_before_provider_call(
    tmp_path: Path,
) -> None:
    """Would fail if a credential-shaped value reached the Provider request boundary."""
    model = CapturingChatModel(responses=iter(("Safe response",)))

    _ = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-2"), TextInput(text="token=secret-value")
        )
    ]

    assert model.request_texts
    assert "secret-value" not in model.request_texts[-1]
    assert "[REDACTED]" in model.request_texts[-1]


async def test_runtime_discovers_skills_from_the_enabled_administrator_root(
    tmp_path: Path,
) -> None:
    """Would fail if Deep Agents could not read an assigned administrator Skill root."""
    skill = tmp_path / "pod-health"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: pod-health\ndescription: Inspect sentinel-workload health.\n---\n",
        encoding="utf-8",
    )
    model = CapturingChatModel(responses=iter(("Skill found",)))

    _ = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-skills"), TextInput(text="inspect workloads")
        )
    ]

    assert "sentinel-workload" in model.request_texts[-1]


async def test_model_middleware_redacts_tool_result_before_the_next_provider_call(
    tmp_path: Path,
) -> None:
    """Would fail if sensitive ToolResult evidence entered the next Provider request."""

    @tool
    def collect_evidence() -> dict[str, str]:
        """Return captured diagnostic evidence."""
        return {"token": "tool-secret-value", "status": "ready"}

    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "collect_evidence",
                            "args": {},
                            "id": "call-1",
                            "type": "tool_call",
                        }
                    ],
                ),
                "Evidence reviewed",
            )
        )
    )

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(collect_evidence,)).run(
            _run_context("run-tool-redaction"), TextInput(text="collect evidence")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "tool_call_proposed",
        "tool_call_completed",
        "message_delta",
        "run_finished",
    ]
    assert len(model.request_texts) == 2
    assert "tool-secret-value" not in model.request_texts[-1]
    assert "[REDACTED]" in model.request_texts[-1]


async def test_budget_breach_finishes_inconclusively_with_usage_and_evidence(
    tmp_path: Path,
) -> None:
    """Would fail if a budget stop lost the evidence and consumption gathered so far."""

    @tool
    def collect_status() -> str:
        """Return one evidence record."""
        return "pod is pending"

    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "collect_status",
                            "args": {},
                            "id": "call-budget",
                            "type": "tool_call",
                        }
                    ],
                ),
            )
        )
    )
    context = replace(_run_context("run-budget"), budget=RunBudget(max_model_turns=1))

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(collect_status,)).run(
            context, TextInput(text="inspect status")
        )
    ]

    finished = events[-1]
    assert finished.type == "run_finished"
    assert finished.outcome == "inconclusive"
    assert finished.consumed_budget.model_turns == 1
    assert finished.consumed_budget.tool_calls == 1
    assert finished.evidence == ("pod is pending",)


def test_operation_prompt_requires_evidence_based_final_contract() -> None:
    """Would fail if an operational answer could omit evidence, verification, or residual risk."""
    prompt = build_system_prompt(
        OperationSnapshot(tool_name="resource_query", status=OperationStatus.INVESTIGATING)
    )

    required_sections: Sequence[str] = (
        "impact",
        "evidence timeline",
        "confirmed facts",
        "root-cause hypotheses",
        "confidence",
        "actions",
        "verification",
        "remaining risk",
    )
    assert all(section in prompt.lower() for section in required_sections)
    assert "toolresult" in prompt.lower()
