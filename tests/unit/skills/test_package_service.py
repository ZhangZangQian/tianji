from __future__ import annotations

import io
import stat
import warnings
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from tianji_ops_agent.domain.models import Actor, AuditEvent
from tianji_ops_agent.skills.service import InvalidSkillPackage, SkillService, _content_digest
from tianji_ops_agent.storage.repositories import InstalledSkillRecord, SkillAssignmentRecord


def zip_bytes(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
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
    def __init__(self) -> None:
        self.events: list[object] = []

    async def append(self, event: object) -> object:
        self.events.append(event)
        return event


class _Repositories:
    def __init__(self) -> None:
        self.installed_skills = _InstalledSkills()
        self.skill_assignments = _Assignments()
        self.audit = _Audit()

    @asynccontextmanager
    async def transaction(self):  # type: ignore[no-untyped-def]
        yield self


@pytest.fixture
def admin_actor() -> Actor:
    return Actor(id="admin-1", organization_id="org-1", roles=frozenset({"admin"}))


@pytest.fixture
def skill_service(tmp_path: Path) -> SkillService:
    return SkillService(data_root=tmp_path / "data", repositories=_Repositories())


async def test_install_rejects_zip_path_traversal(skill_service: SkillService, admin_actor: Actor) -> None:
    """Would fail if an archive could write outside its immutable Skill directory."""
    archive = zip_bytes(
        {
            "../../escape.txt": b"owned",
            "bad/SKILL.md": b"---\nname: bad\ndescription: Use when bad.\n---\n",
        }
    )

    with pytest.raises(InvalidSkillPackage, match="unsafe archive path"):
        await skill_service.install_zip(org_id="org-1", archive=archive, actor=admin_actor)


async def test_install_rejects_archive_bomb_and_duplicate_paths(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if compressed size abuse or colliding archive members bypassed validation."""
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("safe/SKILL.md", b"---\nname: safe\ndescription: Use when safe.\n---\n")
        archive.writestr("safe/reference.txt", b"x" * (17 * 1024 * 1024))
    with pytest.raises(InvalidSkillPackage, match="uncompressed"):
        await skill_service.install_zip(org_id="org-1", archive=bomb.getvalue(), actor=admin_actor)

    duplicate = io.BytesIO()
    with zipfile.ZipFile(duplicate, "w") as archive:
        archive.writestr("safe/SKILL.md", b"---\nname: safe\ndescription: Use when safe.\n---\n")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("safe/SKILL.md", b"---\nname: safe\ndescription: Use when safe.\n---\n")
    with pytest.raises(InvalidSkillPackage, match="duplicate"):
        await skill_service.install_zip(org_id="org-1", archive=duplicate.getvalue(), actor=admin_actor)


async def test_install_rejects_special_entries_multiple_roots_and_unknown_tools(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if ZIP links/devices, ambiguous roots, or unavailable tools reached extraction."""
    symlink = io.BytesIO()
    with zipfile.ZipFile(symlink, "w") as archive:
        link = zipfile.ZipInfo("safe/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, b"outside")
        archive.writestr("safe/SKILL.md", b"---\nname: safe\ndescription: Use when safe.\n---\n")
    with pytest.raises(InvalidSkillPackage, match="unsafe archive path"):
        await skill_service.install_zip(org_id="org-1", archive=symlink.getvalue(), actor=admin_actor)

    multiple_roots = zip_bytes(
        {
            "safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n",
            "other/readme.md": b"unexpected",
        }
    )
    with pytest.raises(InvalidSkillPackage, match="exactly one top-level"):
        await skill_service.install_zip(org_id="org-1", archive=multiple_roots, actor=admin_actor)

    unknown_tool = zip_bytes(
        {
            "safe/SKILL.md": (
                b"---\nname: safe\ndescription: Use when safe.\ntools: [delete_everything]\n---\n"
            )
        }
    )
    with pytest.raises(InvalidSkillPackage, match="unregistered tools"):
        await skill_service.install_zip(org_id="org-1", archive=unknown_tool, actor=admin_actor)


async def test_install_rejects_case_and_unicode_normalized_path_collisions(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if archive members collided on case-insensitive or Unicode-normalizing filesystems."""
    case_collision = zip_bytes(
        {
            "safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n",
            "SAFE/readme.md": b"collision",
        }
    )
    with pytest.raises(InvalidSkillPackage, match="duplicate"):
        await skill_service.install_zip(org_id="org-1", archive=case_collision, actor=admin_actor)

    unicode_collision = zip_bytes(
        {
            "safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n",
            "safe/café.txt": b"one",
            "safe/cafe\u0301.txt": b"two",
        }
    )
    with pytest.raises(InvalidSkillPackage, match="duplicate"):
        await skill_service.install_zip(org_id="org-1", archive=unicode_collision, actor=admin_actor)


def test_content_digest_separates_file_content_from_following_entry_frame(tmp_path: Path) -> None:
    """Would fail if a file body could absorb the next entry's old unlength-prefixed frame."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "a").write_bytes(b"X\x00\x00\x00\x01bFY")
    (second / "a").write_bytes(b"X")
    (second / "b").write_bytes(b"Y")

    assert _content_digest(first) != _content_digest(second)


async def test_install_rolls_back_new_content_when_persistence_fails(
    tmp_path: Path, admin_actor: Actor
) -> None:
    """Would fail if a failed record insert left an untracked executable Skill tree behind."""

    class _FailingInstalledSkills(_InstalledSkills):
        async def add(self, skill: InstalledSkillRecord) -> None:
            del skill
            raise RuntimeError("database unavailable")

    repositories = _Repositories()
    repositories.installed_skills = _FailingInstalledSkills()  # type: ignore[assignment]
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    with pytest.raises(RuntimeError, match="database unavailable"):
        await service.install_zip(
            org_id="org-1",
            archive=zip_bytes(
                {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n"}
            ),
            actor=admin_actor,
        )

    assert not (tmp_path / "data" / "skills" / "org-1" / "safe").exists()


async def test_install_is_content_addressed_idempotent_and_records_actor_audit(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if the same validated package created mutable duplicate versions or no audit."""
    archive = zip_bytes(
        {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# Safe\n"}
    )

    first = await skill_service.install_zip(org_id="org-1", archive=archive, actor=admin_actor)
    second = await skill_service.install_zip(org_id="org-1", archive=archive, actor=admin_actor)

    assert first == second
    assert Path(first.content_root).is_dir()
    assert Path(first.content_root).name == first.digest
    assert len(skill_service.repositories.installed_skills.records) == 1
    assert len(skill_service.repositories.audit.events) == 2
    event = skill_service.repositories.audit.events[0]
    assert isinstance(event, AuditEvent)
    assert event.call.actor == admin_actor
    assert event.call.arguments["previous_digest"] is None
    assert event.call.arguments["new_digest"] == first.digest


async def test_enable_disable_and_upgrade_switch_assignment_without_deleting_versions(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if assignment changes deleted installed content or did not atomically select a version."""
    first = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    enabled = await skill_service.enable(
        org_id="org-1", name="safe", digest=first.digest, profile="default", actor=admin_actor
    )
    disabled = await skill_service.disable(
        org_id="org-1", name="safe", digest=first.digest, profile="default", actor=admin_actor
    )
    upgraded = await skill_service.upgrade(
        org_id="org-1",
        name="safe",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
        ),
        profile="default",
        actor=admin_actor,
    )

    assert enabled.enabled is True
    assert disabled.enabled is False
    assert upgraded.installed_skill_id != first.id
    assert Path(first.content_root).is_dir()


async def test_upgrade_rejects_name_mismatch_and_preserves_other_skill_assignments(
    skill_service: SkillService, admin_actor: Actor
) -> None:
    """Would fail if an upgrade path could replace another Skill's assignment or rename an archive."""
    safe = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    other = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"other/SKILL.md": b"---\nname: other\ndescription: Use when other.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await skill_service.enable(
        org_id="org-1", name="safe", digest=safe.digest, profile="default", actor=admin_actor
    )
    await skill_service.enable(
        org_id="org-1", name="other", digest=other.digest, profile="default", actor=admin_actor
    )

    with pytest.raises(InvalidSkillPackage, match="does not match"):
        await skill_service.upgrade(
            org_id="org-1",
            name="safe",
            archive=zip_bytes(
                {"other/SKILL.md": b"---\nname: other\ndescription: Use when other.\n---\n# v2\n"}
            ),
            profile="default",
            actor=admin_actor,
        )
    await skill_service.upgrade(
        org_id="org-1",
        name="safe",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
        ),
        profile="default",
        actor=admin_actor,
    )

    assignments = await skill_service.repositories.skill_assignments.for_profile("org-1", "default")
    other_assignment = next(item for item in assignments if item.installed_skill_id == other.id)
    assert other_assignment.enabled is True
