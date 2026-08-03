from __future__ import annotations

import io
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.dependencies import get_actor
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.skills.service import SkillService
from tianji_ops_agent.storage.repositories import InstalledSkillRecord, SkillAssignmentRecord


def _archive(body: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(
            "safe/SKILL.md",
            f"---\nname: safe\ndescription: Use when safe.\n---\n{body}\n",
        )
    return output.getvalue()


class _InstalledSkills:
    def __init__(self) -> None:
        self.records: list[InstalledSkillRecord] = []

    async def add(self, skill: InstalledSkillRecord) -> None:
        self.records.append(skill)

    async def find_by_digest(
        self, organization_id: str, name: str, digest: str
    ) -> InstalledSkillRecord | None:
        return next(
            (
                record
                for record in self.records
                if (record.organization_id, record.name, record.digest)
                == (organization_id, name, digest)
            ),
            None,
        )

    async def get(self, installed_skill_id: str) -> InstalledSkillRecord:
        return next(record for record in self.records if record.id == installed_skill_id)


class _Assignments:
    def __init__(self) -> None:
        self.records: list[SkillAssignmentRecord] = []

    async def add(self, assignment: SkillAssignmentRecord) -> None:
        self.records.append(assignment)

    async def update(self, assignment: SkillAssignmentRecord) -> None:
        self.records[self.records.index(next(item for item in self.records if item.id == assignment.id))] = (
            assignment
        )

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]:
        return tuple(
            record
            for record in self.records
            if (record.organization_id, record.agent_profile) == (organization_id, agent_profile)
        )


class _Audit:
    async def append(self, event: object) -> object:
        return event


class _Repositories:
    def __init__(self) -> None:
        self.installed_skills = _InstalledSkills()
        self.skill_assignments = _Assignments()
        self.audit = _Audit()

    async def transaction_lock(self, key: str) -> None:
        del key

    @asynccontextmanager
    async def transaction(self):  # type: ignore[no-untyped-def]
        yield self


def _app(tmp_path: Path, actor: Actor):
    repositories = _Repositories()
    services = AdminRouteServices(
        repositories=repositories,  # type: ignore[arg-type]
        model_profiles={},
        skill_registry=SkillRegistry(tmp_path),
        skill_service=SkillService(data_root=tmp_path / "data", repositories=repositories),
    )
    app = create_app(Settings(database_url="postgresql://unused"), admin_services=services)
    app.dependency_overrides[get_actor] = lambda: actor
    return app


async def test_skill_administration_requires_admin_actor(tmp_path: Path) -> None:
    """Would fail if an ordinary operator could upload organization Agent Skills."""
    app = _app(tmp_path, Actor(id="operator-1", organization_id="org-1", roles=frozenset()))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/v1/admin/skills/install", content=_archive("v1"))

    assert response.status_code == 403


async def test_skill_install_rejects_oversized_declared_body_before_service_invocation(tmp_path: Path) -> None:
    """Would fail if a Content-Length archive cap buffered or invoked the installer first."""
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/v1/admin/skills/install",
            content=b"x",
            headers={"content-length": str(2 * 1024 * 1024 + 1)},
        )

    assert response.status_code == 413


async def test_admin_install_enable_disable_and_upgrade_skill(tmp_path: Path) -> None:
    """Would fail if administrator endpoints did not preserve immutable versions and assignments."""
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        installed = await client.post("/v1/admin/skills/install", content=_archive("v1"))
        version = installed.json()
        enabled = await client.post(
            f"/v1/admin/skills/safe/{version['digest']}/enable?profile=default"
        )
        disabled = await client.post(
            f"/v1/admin/skills/safe/{version['digest']}/disable?profile=default"
        )
        upgraded = await client.post(
            "/v1/admin/skills/safe/upgrade?profile=default", content=_archive("v2")
        )
        mismatched = await client.post(
            "/v1/admin/skills/not-safe/upgrade?profile=default", content=_archive("v3")
        )

    assert installed.status_code == 201
    assert enabled.status_code == 200 and enabled.json()["enabled"] is True
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    assert upgraded.status_code == 200
    assert upgraded.json()["installed_skill_id"] != enabled.json()["installed_skill_id"]
    assert mismatched.status_code == 400
