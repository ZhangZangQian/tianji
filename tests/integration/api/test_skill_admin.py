from __future__ import annotations

import io
import zipfile
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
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

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[InstalledSkillRecord, ...]:
        return tuple(
            sorted(
                (record for record in self.records if record.organization_id == organization_id),
                key=lambda record: (record.name, -record.created_at.timestamp(), record.digest),
            )
        )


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
    reference_root = tmp_path / "reference-skills"
    reference_root.mkdir(exist_ok=True)
    services = AdminRouteServices(
        repositories=repositories,  # type: ignore[arg-type]
        model_profiles={},
        skill_registry=SkillRegistry(reference_root),
        skill_service=SkillService(data_root=tmp_path / "data", repositories=repositories),
    )
    app = create_app(Settings(database_url="postgresql://unused"), admin_services=services)
    app.dependency_overrides[get_actor] = lambda: actor
    return app


def _reference_skill(root: Path) -> None:
    directory = root / "reference-skills" / "reference"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        "---\nname: reference\ndescription: Built-in reference Skill.\n---\n", encoding="utf-8"
    )


async def _install_versions(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, str]]:
    old = await client.post("/v1/admin/skills/install", content=_archive("v1"))
    new = await client.post("/v1/admin/skills/install", content=_archive("v2"))
    assert old.status_code == 201
    assert new.status_code == 201
    return old.json(), new.json()


async def test_skill_administration_projects_selected_profile_and_organization(
    tmp_path: Path,
) -> None:
    """Would fail if the read model leaked filesystem paths, another organization, or profile state."""
    _reference_skill(tmp_path)
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    repositories = app.state.admin_route_services.repositories
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        old_version, new_version = await _install_versions(client)
        default_enabled = await client.post(
            f"/v1/admin/skills/safe/{new_version['digest']}/enable?profile=default"
        )
        canary_enabled = await client.post(
            f"/v1/admin/skills/safe/{old_version['digest']}/enable?profile=canary"
        )
        foreign = InstalledSkillRecord.new(
            organization_id="org-2",
            name="foreign",
            version="foreign-digest",
            digest="foreign-digest",
            content_root="/not/exposed",
            metadata={"description": "Foreign Skill."},
        )
        await repositories.installed_skills.add(
            replace(foreign, created_at=datetime(2026, 8, 4, tzinfo=UTC))
        )
        response = await client.get("/v1/admin/skills?profile=default")

    assert default_enabled.status_code == 200
    assert canary_enabled.status_code == 200
    assert response.status_code == 200
    payload = response.json()
    assert payload["profile"] == "default"
    assert payload["reference"] == [
        {"name": "reference", "description": "Built-in reference Skill."}
    ]
    assert [item["digest"] for item in payload["installed"]] == [
        new_version["digest"],
        old_version["digest"],
    ]
    assert payload["installed"][0]["enabled"] is True
    assert payload["installed"][0]["assignment_id"] == default_enabled.json()["id"]
    assert payload["installed"][1]["enabled"] is False
    assert payload["installed"][1]["assignment_id"] is None
    assert all("content_root" not in item and "path" not in item for item in payload["installed"])
    assert all(item["name"] != "foreign" for item in payload["installed"])


async def test_skill_administration_rejects_invalid_profile(tmp_path: Path) -> None:
    """Would fail if GET bypassed the assignment profile identifier validation."""
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/v1/admin/skills?profile=not/a-profile")

    assert response.status_code == 400


async def test_skill_administration_read_requires_admin_actor(tmp_path: Path) -> None:
    """Would fail if an ordinary operator could inspect organization Skill versions."""
    app = _app(tmp_path, Actor(id="operator-1", organization_id="org-1", roles=frozenset()))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/v1/admin/skills?profile=default")

    assert response.status_code == 403


async def test_skill_administration_projects_only_the_requested_profile(tmp_path: Path) -> None:
    """Would fail if canary inherited the default profile's enabled assignment."""
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        old_version, new_version = await _install_versions(client)
        default_enabled = await client.post(
            f"/v1/admin/skills/safe/{new_version['digest']}/enable?profile=default"
        )
        canary_enabled = await client.post(
            f"/v1/admin/skills/safe/{old_version['digest']}/enable?profile=canary"
        )
        response = await client.get("/v1/admin/skills?profile=canary")

    assert default_enabled.status_code == 200
    assert canary_enabled.status_code == 200
    assert response.status_code == 200
    installed = response.json()["installed"]
    assert [item["digest"] for item in installed] == [new_version["digest"], old_version["digest"]]
    assert installed[0]["enabled"] is False
    assert installed[0]["assignment_id"] is None
    assert installed[1]["enabled"] is True
    assert installed[1]["assignment_id"] == canary_enabled.json()["id"]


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


async def test_skill_upgrade_name_mismatch_detail_follows_accept_language(
    tmp_path: Path,
) -> None:
    """Would fail if InvalidSkillPackage details did not follow the request locale."""
    app = _app(tmp_path, Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"})))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        english = await client.post(
            "/v1/admin/skills/not-safe/upgrade?profile=default",
            content=_archive("v3"),
        )
        chinese = await client.post(
            "/v1/admin/skills/not-safe/upgrade?profile=default",
            content=_archive("v3"),
            headers={"Accept-Language": "zh-CN"},
        )

    assert english.status_code == 400
    assert english.json()["detail"] == "upgrade path Skill name does not match archive"
    assert chinese.status_code == 400
    assert chinese.json()["detail"] == "升级路径的 Skill 名称与压缩包不匹配"
