"""Authenticated conversation, run, event-stream, and operation routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.responses import StreamingResponse

from tianji_ops_agent.agent.contracts import AgentRuntime, RunContext, TextInput
from tianji_ops_agent.api.dependencies import get_actor
from tianji_ops_agent.domain.models import Actor, Scope
from tianji_ops_agent.domain.states import RunStatus
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.sessions.repository import AgentRunRecord, ConversationRecord, OperationRecord
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.repositories import RepositoryBundle

_TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.FINISHED, RunStatus.FAILED, RunStatus.CANCELLED}
)


class ConversationScopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: str | None = None
    cluster_ids: tuple[str, ...] = ()
    namespaces: tuple[str, ...] = ()

    @field_validator("environment", mode="after")
    @classmethod
    def normalize_environment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("environment must not be blank")
        return normalized

    @field_validator("cluster_ids", "namespaces", mode="after")
    @classmethod
    def normalize_scope_list(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(value.strip() for value in values)
        if any(not value for value in normalized):
            raise ValueError("scope values must not be blank")
        if len(set(normalized)) != len(normalized):
            raise ValueError("scope values must be unique")
        return normalized


class ConversationCreateScopeInput(ConversationScopeInput):
    environment: str
    cluster_ids: tuple[str, ...] = Field(min_length=1)


class ConversationCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ConversationCreateScopeInput
    title: str | None = Field(default=None, max_length=200)


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=16_384)

    @field_validator("text", mode="after")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


@dataclass
class ChatRouteServices:
    sessions: SessionService
    runtime: AgentRuntime
    agent_profile: str
    model_profile: str
    poll_interval_seconds: float = 0.05
    active_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)

    def start(
        self,
        run: AgentRunRecord,
        *,
        actor: Actor,
        target_scopes: tuple[Scope, ...],
    ) -> None:
        self._start_managed(
            run.id,
            self._execute(run, actor=actor, target_scopes=target_scopes),
        )

    async def start_alert_run(self, run_id: str) -> None:
        """Register a newly ingested alert before any repository lookup can outlive shutdown."""
        self._start_managed(run_id, self._execute_alert_run(run_id))

    def _start_managed(
        self,
        run_id: str,
        operation: Coroutine[object, object, None],
    ) -> None:
        current = self.active_tasks.get(run_id)
        if current is not None and not current.done():
            operation.close()
            return
        task = asyncio.create_task(
            self._consume_run_failure(run_id, operation),
            name=f"agent-run:{run_id}",
        )
        self.active_tasks[run_id] = task
        task.add_done_callback(
            lambda completed: self._discard_completed_task(run_id, completed)
        )

    def _discard_completed_task(self, run_id: str, completed: asyncio.Task[None]) -> None:
        if self.active_tasks.get(run_id) is completed:
            self.active_tasks.pop(run_id, None)

    async def _consume_run_failure(self, run_id: str, operation: Awaitable[None]) -> None:
        try:
            await operation
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - persist terminal state instead of leaking detached tasks
            try:
                await self.sessions.cancel_run(run_id)
            except (KeyError, LookupError, ValueError):
                # A concurrent cleanup may have removed an alert-created run already.
                pass

    async def _execute_alert_run(self, run_id: str) -> None:
        """Run a newly ingested alert through the same general AgentRuntime entrypoint."""
        run = await self.sessions.repositories.runs.get(run_id)
        conversation = await self.sessions.repositories.conversations.get(run.conversation_id)
        raw_scope = conversation.context.get("scope", {})
        scope = ConversationScopeInput.model_validate(raw_scope)
        cluster_ids = scope.cluster_ids
        roles = {"operator"}
        if scope.environment is not None:
            roles.add(f"environment:{scope.environment}")
        roles.update(f"cluster:{cluster_id}" for cluster_id in cluster_ids)
        roles.update(f"namespace:{namespace}" for namespace in scope.namespaces)
        actor = Actor(
            id="alertmanager",
            organization_id=conversation.organization_id,
            roles=frozenset(roles),
        )
        await self._execute(
            run,
            actor=actor,
            target_scopes=_target_scopes(conversation.organization_id, conversation.context),
        )

    async def _execute(
        self,
        run: AgentRunRecord,
        *,
        actor: Actor,
        target_scopes: tuple[Scope, ...],
    ) -> None:
        operation = await self.sessions.repositories.operations.for_run(run.id)
        context = RunContext(
            run_id=run.id,
            org_id=actor.organization_id,
            agent_profile=self.agent_profile,
            model_profile=self.model_profile,
            operation=operation.snapshot if operation is not None else None,
            operation_id=operation.id if operation is not None else None,
            actor=actor,
            target_scopes=target_scopes,
            locale=run.locale,
        )
        async for event in self.runtime.run(context, TextInput(text=run.input_text)):
            await self.sessions.apply_agent_event(run.id, event)

    async def cancel(self, run_id: str) -> AgentRunRecord:
        task = self.active_tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        return await self.sessions.cancel_run(run_id)

    async def shutdown(self) -> None:
        """Cancel and persist every run still owned by this process."""
        for run_id in tuple(self.active_tasks):
            await self.cancel(run_id)


router = APIRouter(prefix="/v1", tags=["chat"])


@router.get("/workspace/targets")
async def workspace_targets(
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> dict[str, object]:
    """Return only target identifiers the authenticated actor may select."""
    repositories = cast(RepositoryBundle, _services(request).sessions.repositories)
    environments, clusters = await asyncio.gather(
        repositories.environments.list_for_organization(actor.organization_id),
        repositories.clusters.list_for_organization(actor.organization_id),
    )
    broad_environment = _has_broad_claim(actor, "environment")
    broad_cluster = _has_broad_claim(actor, "cluster")
    broad_namespace = _has_broad_claim(actor, "namespace")
    exact_environments = _exact_claims(actor.roles, "environment")
    visible_environment_names = {
        environment.name
        for environment in environments
        if broad_environment or environment.name in exact_environments
    } | exact_environments
    environment_names_by_id = {
        environment.id: environment.name for environment in environments
    }
    exact_clusters = _exact_claims(actor.roles, "cluster")
    visible_clusters = []
    for cluster in clusters:
        if not broad_cluster and cluster.external_id not in exact_clusters:
            continue
        environment_name = (
            environment_names_by_id.get(cluster.environment_id)
            if cluster.environment_id is not None
            else None
        )
        if environment_name is not None and environment_name not in visible_environment_names:
            continue
        visible_clusters.append(
            {
                "external_id": cluster.external_id,
                "name": cluster.name,
                "environment": environment_name,
            }
        )
    visible_clusters.sort(key=lambda item: (str(item["name"]), str(item["external_id"])))
    return {
        "environments": [
            {"name": name} for name in sorted(visible_environment_names)
        ],
        "clusters": visible_clusters,
        "namespaces": sorted(_exact_claims(actor.roles, "namespace")),
        "allow_custom_environment": broad_environment,
        "allow_custom_namespaces": broad_namespace,
    }


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    payload: ConversationCreateInput,
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> dict[str, object]:
    services = _services(request)
    repositories = cast(RepositoryBundle, services.sessions.repositories)
    try:
        await repositories.organizations.get(actor.organization_id)
    except (KeyError, LookupError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr("errors.organization_not_found", _locale(request)),
        ) from exc
    _authorize_scope(actor, payload.scope, _locale(request))
    context = {"scope": payload.scope.model_dump(mode="json")}
    conversation = ConversationRecord.new(
        organization_id=actor.organization_id,
        title=payload.title,
        context=context,
    )
    await services.sessions.repositories.conversations.add(conversation)
    return _conversation_response(conversation)


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_message(
    conversation_id: str,
    payload: MessageInput,
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> dict[str, object]:
    services = _services(request)
    conversation = await _conversation_for_actor(
        services, conversation_id, actor, _locale(request)
    )
    run = await services.sessions.handle_input(
        conversation_id=conversation.id,
        input_text=payload.text,
        locale=_locale(request),
    )
    services.start(
        run,
        actor=actor,
        target_scopes=_target_scopes(actor.organization_id, conversation.context),
    )
    return _run_response(run)


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: str,
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> StreamingResponse:
    services = _services(request)
    await _run_for_actor(services, run_id, actor, _locale(request))
    last_event_id = _last_event_id(request)
    return StreamingResponse(
        _stream_events(request, services, run_id, last_event_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> dict[str, object]:
    services = _services(request)
    run = await _run_for_actor(services, run_id, actor, _locale(request))
    if run.status in _TERMINAL_RUN_STATUSES:
        return _run_response(run)
    cancelled = await services.cancel(run_id)
    return _run_response(cancelled)


@router.get("/operations/{operation_id}")
async def get_operation(
    operation_id: str,
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> dict[str, object]:
    services = _services(request)
    try:
        operation = await services.sessions.repositories.operations.get(operation_id)
    except (KeyError, LookupError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr("errors.operation_not_found", _locale(request)),
        ) from exc
    await _run_for_actor(services, operation.run_id, actor, _locale(request))
    return _operation_response(operation)


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", "en-US")


def _services(request: Request) -> ChatRouteServices:
    services = getattr(request.app.state, "chat_route_services", None)
    if not isinstance(services, ChatRouteServices):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr("errors.chat_service_unavailable", _locale(request)),
        )
    return services


async def _conversation_for_actor(
    services: ChatRouteServices,
    conversation_id: str,
    actor: Actor,
    locale: str,
) -> ConversationRecord:
    try:
        conversation = await services.sessions.repositories.conversations.get(conversation_id)
    except (KeyError, LookupError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr("errors.conversation_not_found", locale),
        ) from exc
    if conversation.organization_id != actor.organization_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr("errors.forbidden", locale))
    try:
        persisted_scope = ConversationScopeInput.model_validate(
            conversation.context.get("scope", {})
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr("errors.forbidden", locale)) from exc
    _authorize_scope(actor, persisted_scope, locale)
    return conversation


async def _run_for_actor(
    services: ChatRouteServices,
    run_id: str,
    actor: Actor,
    locale: str,
) -> AgentRunRecord:
    try:
        run = await services.sessions.repositories.runs.get(run_id)
    except (KeyError, LookupError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr("errors.run_not_found", locale)) from exc
    await _conversation_for_actor(services, run.conversation_id, actor, locale)
    return run


def _authorize_scope(actor: Actor, scope: ConversationScopeInput, locale: str) -> None:
    if "admin" in actor.roles:
        return
    if scope.environment is not None and not _claim_allows(
        actor.roles, "environment", scope.environment
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr("errors.forbidden", locale))
    if any(not _claim_allows(actor.roles, "cluster", cluster) for cluster in scope.cluster_ids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr("errors.forbidden", locale))
    if any(
        not _claim_allows(actor.roles, "namespace", namespace) for namespace in scope.namespaces
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr("errors.forbidden", locale))


def _claim_allows(roles: frozenset[str], dimension: str, value: str) -> bool:
    return f"{dimension}:*" in roles or f"{dimension}:{value}" in roles


def _has_broad_claim(actor: Actor, dimension: str) -> bool:
    return "admin" in actor.roles or f"{dimension}:*" in actor.roles


def _exact_claims(roles: frozenset[str], dimension: str) -> set[str]:
    prefix = f"{dimension}:"
    claims = set()
    for role in roles:
        if not role.startswith(prefix) or role == f"{dimension}:*":
            continue
        value = role.removeprefix(prefix)
        if value.strip():
            claims.add(value)
    return claims


def _target_scopes(
    organization_id: str,
    context: Mapping[str, object],
) -> tuple[Scope, ...]:
    raw_scope = context.get("scope", {})
    scope = ConversationScopeInput.model_validate(raw_scope)
    cluster_ids: tuple[str | None, ...] = scope.cluster_ids or (None,)
    return tuple(
        Scope(
            organization_id=organization_id,
            environment=scope.environment,
            cluster=cluster_id,
            namespaces=scope.namespaces,
        )
        for cluster_id in cluster_ids
    )


def _last_event_id(request: Request) -> int:
    raw = request.headers.get("Last-Event-ID")
    if raw is None:
        return 0
    try:
        position = int(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr("errors.invalid_last_event_id", _locale(request)),
        ) from exc
    if position < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr("errors.invalid_last_event_id", _locale(request)),
        )
    return position


async def _stream_events(
    request: Request,
    services: ChatRouteServices,
    run_id: str,
    last_position: int,
) -> AsyncIterator[str]:
    emitted = last_position
    while True:
        events = await services.sessions.repositories.application_events.for_aggregate(run_id)
        for event in events:
            if event.position is None or event.position <= emitted:
                continue
            payload = dict(event.payload)
            payload.setdefault("type", event.event_type)
            operation = await services.sessions.repositories.operations.for_run(run_id)
            if operation is not None:
                payload["operation"] = _operation_response(operation)
            yield _sse_event(event.position, event.event_type, payload)
            emitted = event.position
        run = await services.sessions.repositories.runs.get(run_id)
        if run.status in _TERMINAL_RUN_STATUSES and all(
            event.position is None or event.position <= emitted for event in events
        ):
            return
        if await request.is_disconnected():
            return
        await asyncio.sleep(services.poll_interval_seconds)


def _sse_event(position: int, event_type: str, payload: Mapping[str, object]) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return f"id: {position}\nevent: {event_type}\ndata: {data}\n\n"


def _conversation_response(conversation: ConversationRecord) -> dict[str, object]:
    scope = conversation.context.get("scope", {})
    return {
        "id": conversation.id,
        "organization_id": conversation.organization_id,
        "status": conversation.status.value,
        "title": conversation.title,
        "scope": scope,
        "created_at": conversation.created_at.isoformat(),
    }


def _run_response(run: AgentRunRecord) -> dict[str, object]:
    return {
        "id": run.id,
        "conversation_id": run.conversation_id,
        "status": run.status.value,
        "outcome": run.outcome.value if run.outcome is not None else None,
        "created_at": run.created_at.isoformat(),
    }


def _operation_response(operation: OperationRecord) -> dict[str, object]:
    return {
        "id": operation.id,
        "run_id": operation.run_id,
        "tool_name": operation.tool_name,
        "status": operation.status.value,
        "outcome": operation.outcome.value if operation.outcome is not None else None,
        "evidence_references": list(operation.snapshot.evidence_references),
    }
