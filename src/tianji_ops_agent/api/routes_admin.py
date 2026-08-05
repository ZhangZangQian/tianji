"""Read-only administrator catalogs for clusters, models, and Skills."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, status

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway
from tianji_ops_agent.agent.model_profiles import ModelProfile
from tianji_ops_agent.api.dependencies import require_admin
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.skills.service import (
    MAX_ARCHIVE_BYTES,
    InvalidSkillPackage,
    SkillService,
    UnknownSkillVersion,
)
from tianji_ops_agent.storage.repositories import ClusterRecord, SkillAssignmentRecord


class _ClusterCatalog(Protocol):
    async def list_for_organization(self, organization_id: str) -> tuple[ClusterRecord, ...]: ...


class _AdminRepositories(Protocol):
    @property
    def clusters(self) -> _ClusterCatalog: ...


@dataclass(frozen=True)
class AdminRouteServices:
    repositories: _AdminRepositories
    model_profiles: dict[str, ModelProfile]
    skill_registry: SkillRegistry
    skill_service: SkillService | None = None
    cluster_gateway: ClusterGateway | None = None


router = APIRouter(prefix="/v1/admin", tags=["admin"])


@router.get("/clusters")
async def list_clusters(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
) -> list[dict[str, object]]:
    services = _services(request)
    records = await services.repositories.clusters.list_for_organization(actor.organization_id)
    return [
        {
            "id": record.id,
            "external_id": record.external_id,
            "name": record.name,
            "environment_id": record.environment_id,
        }
        for record in records
    ]


@router.get("/executors")
async def list_executors(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
) -> list[dict[str, object]]:
    """Expose only allowlisted operational connection facts; never credentials or task payloads."""
    gateway = _services(request).cluster_gateway
    if gateway is None:
        return []
    return [
        {
            "cluster_id": health.cluster_id,
            "executor_id": health.executor_id,
            "connected": health.connected,
            "connected_at": health.connected_at.isoformat() if health.connected_at else None,
            "last_heartbeat_at": (
                health.last_heartbeat_at.isoformat() if health.last_heartbeat_at else None
            ),
        }
        for health in gateway.connection_healths(actor.organization_id)
    ]


@router.get("/models")
async def list_models(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
) -> list[dict[str, str]]:
    del actor
    services = _services(request)
    return [
        {"id": profile.id, "provider": profile.provider, "model": profile.model}
        for profile in sorted(services.model_profiles.values(), key=lambda item: item.id)
    ]


@router.get("/skills")
async def list_skills(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
    profile: str = "default",
) -> dict[str, object]:
    service = _skill_service(request)
    try:
        installed = await service.list_installed(
            org_id=actor.organization_id,
            profile=profile,
            actor=actor,
        )
    except InvalidSkillPackage as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc
    services = _services(request)
    entries = sorted(
        (entry for entry in services.skill_registry.configured_root.iterdir() if entry.is_dir()),
        key=lambda entry: entry.name,
    )
    reference_skills = tuple(services.skill_registry.load(entry) for entry in entries)
    return {
        "profile": profile,
        "reference": [
            {"name": metadata.name, "description": metadata.description}
            for metadata in reference_skills
        ],
        "installed": [
            {
                "id": item.id,
                "name": item.name,
                "digest": item.digest,
                "version": item.version,
                "description": item.description,
                "created_at": item.created_at.isoformat(),
                "enabled": item.enabled,
                "assignment_id": item.assignment_id,
            }
            for item in installed
        ],
    }


@router.post("/skills/install", status_code=status.HTTP_201_CREATED)
async def install_skill(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
) -> dict[str, str]:
    """Install one ZIP sent as an administrator-authenticated request body."""
    service = _skill_service(request)
    try:
        installed = await service.install_zip(
            org_id=actor.organization_id,
            archive=await _read_archive(request),
            actor=actor,
        )
    except InvalidSkillPackage as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc
    return {"name": installed.name, "digest": installed.digest, "version": installed.version}


@router.post("/skills/{name}/{digest}/enable")
async def enable_skill(
    request: Request,
    name: str,
    digest: str,
    profile: str,
    actor: Annotated[Actor, Depends(require_admin)],
) -> dict[str, object]:
    assignment = await _set_skill_enabled(
        request, actor=actor, name=name, digest=digest, profile=profile, enabled=True
    )
    return _assignment_response(assignment)


@router.post("/skills/{name}/{digest}/disable")
async def disable_skill(
    request: Request,
    name: str,
    digest: str,
    profile: str,
    actor: Annotated[Actor, Depends(require_admin)],
) -> dict[str, object]:
    assignment = await _set_skill_enabled(
        request, actor=actor, name=name, digest=digest, profile=profile, enabled=False
    )
    return _assignment_response(assignment)


@router.post("/skills/{name}/upgrade")
async def upgrade_skill(
    request: Request,
    name: str,
    profile: str,
    actor: Annotated[Actor, Depends(require_admin)],
) -> dict[str, object]:
    service = _skill_service(request)
    try:
        assignment = await service.upgrade(
            org_id=actor.organization_id,
            name=name,
            archive=await _read_archive(request),
            profile=profile,
            actor=actor,
        )
    except InvalidSkillPackage as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc
    except UnknownSkillVersion as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc
    return _assignment_response(assignment)


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", "en-US")


def _services(request: Request) -> AdminRouteServices:
    services = getattr(request.app.state, "admin_route_services", None)
    if not isinstance(services, AdminRouteServices):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr("errors.admin_service_unavailable", _locale(request)),
        )
    return services


def _skill_service(request: Request) -> SkillService:
    service = _services(request).skill_service
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr("errors.skill_admin_unavailable", _locale(request)),
        )
    return service


async def _read_archive(request: Request) -> bytes:
    raw_length = request.headers.get("content-length")
    if raw_length is not None:
        try:
            declared_length = int(raw_length)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=tr("errors.invalid_content_length", _locale(request))) from exc
        if declared_length < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=tr("errors.invalid_content_length", _locale(request)))
        if declared_length > MAX_ARCHIVE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=tr("errors.skill_archive_too_large", _locale(request)),
            )
    chunks: list[bytes] = []
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_ARCHIVE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=tr("errors.skill_archive_too_large", _locale(request)),
                )
            chunks.append(chunk)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=tr("errors.invalid_request_body", _locale(request))) from exc
    return b"".join(chunks)


async def _set_skill_enabled(
    request: Request,
    *,
    actor: Actor,
    name: str,
    digest: str,
    profile: str,
    enabled: bool,
) -> SkillAssignmentRecord:
    service = _skill_service(request)
    try:
        if enabled:
            return await service.enable(
                org_id=actor.organization_id,
                name=name,
                digest=digest,
                profile=profile,
                actor=actor,
            )
        return await service.disable(
            org_id=actor.organization_id,
            name=name,
            digest=digest,
            profile=profile,
            actor=actor,
        )
    except InvalidSkillPackage as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc
    except UnknownSkillVersion as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr(
                exc.message_key or str(exc),
                _locale(request),
                **exc.message_params,
            ),
        ) from exc


def _assignment_response(assignment: SkillAssignmentRecord) -> dict[str, object]:
    return {
        "id": assignment.id,
        "installed_skill_id": assignment.installed_skill_id,
        "profile": assignment.agent_profile,
        "enabled": assignment.enabled,
    }
