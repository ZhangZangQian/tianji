from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from tianji_ops_agent.agent.events import (
    AgentEvent,
    BudgetConsumption,
    MessageDelta,
    ReasoningDelta,
    RunFinished,
    RunStarted,
)
from tianji_ops_agent.agent.runtime import RunContext, TextInput
from tianji_ops_agent.api.dependencies import JwtActorResolver

from .test_chat_api import JWT_KEY, NOW, ORG_UUID, _actor, _app, _ChatRuntime, _Repositories

VALID_SCOPE = {
    "environment": "prod",
    "cluster_ids": ["cluster-a"],
    "namespaces": ["payments"],
}


def _parse_sse(body: str) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for block in body.strip().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            fields[key] = value.lstrip()
        if "data" in fields:
            payload = json.loads(fields["data"])
            payload["id"] = fields["id"]
            events.append(payload)
    return events


async def _finished_run(
    client: httpx.AsyncClient, runtime: _ChatRuntime
) -> tuple[dict[str, object], list[dict[str, object]]]:
    conversation = (
        await client.post("/v1/conversations", json={"scope": VALID_SCOPE})
    ).json()
    run = (
        await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "hello"},
        )
    ).json()
    await runtime.started.wait()
    response = await client.get(f"/v1/runs/{run['id']}/events")
    return run, _parse_sse(response.text)


@pytest.mark.asyncio
async def test_plain_chat_sse_finishes_without_operation_event() -> None:
    """Would fail if pure chat emitted an Operation lifecycle event."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        _, events = await _finished_run(client, runtime)

    assert [event["type"] for event in events][-1] == "run_finished"
    assert all(event["type"] != "operation_created" for event in events)


@pytest.mark.asyncio
async def test_last_event_id_replays_only_later_persisted_events() -> None:
    """Would fail if reconnect duplicated already acknowledged Agent events."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        run, events = await _finished_run(client, runtime)
        delta = next(event for event in events if event["type"] == "message_delta")
        replay = await client.get(
            f"/v1/runs/{run['id']}/events",
            headers={"Last-Event-ID": str(delta["id"])},
        )

    replayed = _parse_sse(replay.text)
    assert [event["type"] for event in replayed] == ["run_finished"]
    assert int(str(replayed[0]["id"])) > int(str(delta["id"]))


@pytest.mark.asyncio
async def test_sse_rejects_actor_from_other_organization() -> None:
    """Would fail if knowing a run UUID bypassed tenant ownership checks."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    owner_app = _app(repositories, runtime, actor=_actor())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="http://testserver"
    ) as client:
        run, _ = await _finished_run(client, runtime)

    outsider_app = _app(repositories, runtime, actor=_actor(org_id="org-2"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=outsider_app), base_url="http://testserver"
    ) as client:
        response = await client.get(f"/v1/runs/{run['id']}/events")

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_sse_stream_accepts_authorization_bearer_header() -> None:
    """Would fail if streaming auth depended on EventSource-style cookie credentials."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    resolver = JwtActorResolver(
        key=JWT_KEY,
        issuer="https://issuer.example",
        audience="tianji-agent",
        algorithms=("HS256",),
    )
    app = _app(repositories, runtime, resolver=resolver)
    from datetime import timedelta

    import jwt

    token = jwt.encode(
        {
            "iss": "https://issuer.example",
            "aud": "tianji-agent",
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": ORG_UUID,
            "roles": [
                "operator",
                "environment:prod",
                "cluster:cluster-a",
                "namespace:payments",
            ],
        },
        JWT_KEY,
        algorithm="HS256",
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=headers
    ) as client:
        conversation = (
            await client.post("/v1/conversations", json={"scope": VALID_SCOPE})
        ).json()
        run = (
            await client.post(
                f"/v1/conversations/{conversation['id']}/messages",
                json={"text": "hello"},
            )
        ).json()
        await runtime.started.wait()
        async with client.stream("GET", f"/v1/runs/{run['id']}/events") as response:
            body = b"".join([chunk async for chunk in response.aiter_bytes()]).decode()

    assert response.status_code == 200
    assert _parse_sse(body)[-1]["type"] == "run_finished"


class _MaliciousRuntime(_ChatRuntime):
    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        del input
        self.started.set()
        yield RunStarted(run_id=context.run_id)
        yield MessageDelta(text='<img src=x onerror="alert(1)">')
        yield RunFinished(
            outcome="responded",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=0,
                concurrent_tool_calls=0,
                elapsed_seconds=0,
                estimated_model_cost=0,
            ),
        )


class _ReasoningRuntime(_ChatRuntime):
    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        del input
        self.started.set()
        yield RunStarted(run_id=context.run_id)
        yield ReasoningDelta(text="Check cluster health.")
        yield MessageDelta(text="Both clusters are healthy.")
        yield RunFinished(
            outcome="responded",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=0,
                concurrent_tool_calls=0,
                elapsed_seconds=0,
                estimated_model_cost=0,
            ),
        )


@pytest.mark.asyncio
async def test_sse_preserves_reasoning_before_message_without_provider_metadata() -> None:
    """Would fail if SSE reordered reasoning or expanded its public payload."""
    repositories = _Repositories()
    runtime = _ReasoningRuntime()
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        _, events = await _finished_run(client, runtime)

    presentation_events = [
        event for event in events if event["type"] in {"reasoning_delta", "message_delta"}
    ]
    assert [event["type"] for event in presentation_events] == [
        "reasoning_delta",
        "message_delta",
    ]
    assert set(presentation_events[0]) == {"id", "type", "text"}
    assert presentation_events[0]["text"] == "Check cluster health."


@pytest.mark.asyncio
async def test_sse_serializes_untrusted_tool_text_as_json_data() -> None:
    """Would fail if SSE itself interpolated untrusted output into an HTML event payload."""
    repositories = _Repositories()
    runtime = _MaliciousRuntime()
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post("/v1/conversations", json={"scope": VALID_SCOPE})
        ).json()
        run = (
            await client.post(
                f"/v1/conversations/{conversation['id']}/messages",
                json={"text": "hello"},
            )
        ).json()
        await runtime.started.wait()
        await asyncio.sleep(0)
        response = await client.get(f"/v1/runs/{run['id']}/events")

    events = _parse_sse(response.text)
    delta = next(event for event in events if event["type"] == "message_delta")
    assert delta["text"] == '<img src=x onerror="alert(1)">'
