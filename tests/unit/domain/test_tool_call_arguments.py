"""ToolCall argument freezing must accept Pydantic-coerced tuple values.

The shell_run adapter validates model arguments through ShellRunInput, whose
`command` field is `tuple[str, ...]`. Pydantic coerces the model's JSON array
into a tuple before the adapter builds a ToolCall, so ToolCall argument
freezing (a JSON-safety check) must tolerate tuple values as list-equivalent.
"""

from __future__ import annotations

import pytest

from tianji_ops_agent.domain.models import Actor, Scope, ToolCall


def _tool_call(**arguments: object) -> ToolCall:
    return ToolCall(
        id="call-1",
        name="shell_run",
        arguments=arguments,
        actor=Actor(id="operator-1", organization_id="org-1", roles=frozenset({"admin"})),
        scope=Scope(organization_id="org-1"),
    )


def test_tool_call_accepts_tuple_argument_vector() -> None:
    call = _tool_call(
        command=("kubectl", "version"),
        namespace="default",
        classification="read_only",
    )
    assert call.arguments["command"] == ("kubectl", "version")


def test_tool_call_accepts_list_argument_vector() -> None:
    call = _tool_call(
        command=["kubectl", "version"],
        namespace="default",
        classification="read_only",
    )
    assert call.arguments["command"] == ("kubectl", "version")


def test_tool_call_serializes_frozen_tuples_as_json_arrays() -> None:
    call = _tool_call(command=("kubectl", "version"), namespace="default")
    dumped = call.model_dump(mode="json")
    assert dumped["arguments"]["command"] == ["kubectl", "version"]


def test_tool_call_rejects_non_json_argument_values() -> None:
    with pytest.raises(ValueError):
        _tool_call(command=("kubectl", object()))
