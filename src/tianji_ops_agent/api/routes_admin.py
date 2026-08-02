"""Read-only administrator catalogs for clusters, models, and Skills."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, status

from tianji_ops_agent.agent.model_gateway import ModelProfile
from tianji_ops_agent.api.dependencies import require_admin
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.storage.repositories import ClusterRecord


class _ClusterCatalog(Protocol):
    async def list_for_organization(self, organization_id: str) -> tuple[ClusterRecord, ...]: ...


class _AdminRepositories(Protocol):
    clusters: _ClusterCatalog


@dataclass(frozen=True)
class AdminRouteServices:
    repositories: _AdminRepositories
    model_profiles: dict[str, ModelProfile]
    skill_registry: SkillRegistry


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
            "metadata": dict(record.metadata),
        }
        for record in records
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
) -> list[dict[str, str]]:
    del actor
    services = _services(request)
    entries = sorted(
        (entry for entry in services.skill_registry.configured_root.iterdir() if entry.is_dir()),
        key=lambda entry: entry.name,
    )
    return [
        {
            "name": metadata.name,
            "description": metadata.description,
            "path": str(metadata.path),
        }
        for metadata in (services.skill_registry.load(entry) for entry in entries)
    ]


def _services(request: Request) -> AdminRouteServices:
    services = getattr(request.app.state, "admin_route_services", None)
    if not isinstance(services, AdminRouteServices):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin service unavailable",
        )
    return services
