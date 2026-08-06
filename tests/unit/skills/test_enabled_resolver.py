from __future__ import annotations

from pathlib import Path

import pytest
from deepagents import create_deep_agent
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import HumanMessage

from tianji_ops_agent.agent.runtime import _skill_backend, _skill_permissions, _skill_sources
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry
from tianji_ops_agent.storage.repositories import InstalledSkillRecord, SkillAssignmentRecord


class _InstalledSkills:
    def __init__(self, records: list[InstalledSkillRecord]) -> None:
        self.records = records

    async def get(self, installed_skill_id: str) -> InstalledSkillRecord:
        return next(record for record in self.records if record.id == installed_skill_id)


class _Assignments:
    def __init__(self, records: list[SkillAssignmentRecord]) -> None:
        self.records = records

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]:
        return tuple(
            item
            for item in self.records
            if item.organization_id == organization_id and item.agent_profile == agent_profile
        )


class _Repositories:
    def __init__(self, skills: list[InstalledSkillRecord], assignments: list[SkillAssignmentRecord]) -> None:
        self.installed_skills = _InstalledSkills(skills)
        self.skill_assignments = _Assignments(assignments)


def _skill(root: Path, org: str, name: str, digest: str) -> InstalledSkillRecord:
    directory = root / org / name / digest
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use when {name}.\n---\n", encoding="utf-8"
    )
    return InstalledSkillRecord.new(
        organization_id=org,
        name=name,
        version=digest,
        digest=digest,
        content_root=str(directory),
    )


async def test_repository_resolver_uses_only_enabled_exact_org_profile_paths(tmp_path: Path) -> None:
    """Would fail if a disabled, foreign, or other-profile installed Skill reached an Agent run."""
    root = tmp_path / "data" / "skills"
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    (trusted / "reference").mkdir()
    (trusted / "reference" / "SKILL.md").write_text(
        "---\nname: reference\ndescription: Use when reference.\n---\n", encoding="utf-8"
    )
    allowed = _skill(root, "org-1", "safe", "a" * 64)
    disabled = _skill(root, "org-1", "disabled", "b" * 64)
    foreign = _skill(root, "org-2", "foreign", "c" * 64)
    assignments = [
        SkillAssignmentRecord.new(organization_id="org-1", installed_skill_id=allowed.id, agent_profile="triage"),
        SkillAssignmentRecord.new(
            organization_id="org-1", installed_skill_id=disabled.id, agent_profile="triage", enabled=False
        ),
        SkillAssignmentRecord.new(organization_id="org-2", installed_skill_id=foreign.id, agent_profile="triage"),
    ]
    resolver = RepositorySkillResolver(
        trusted_registry=SkillRegistry(trusted), installed_root=root, repositories=_Repositories(
            [allowed, disabled, foreign], assignments
        )
    )

    roots = await resolver.enabled_roots("org-1", "triage")

    assert roots == [trusted, Path(allowed.content_root)]


async def test_enabled_persisted_skill_is_discoverable_only_for_its_exact_assignment(
    tmp_path: Path,
) -> None:
    """Would fail if an enabled immutable Skill directory were passed as a collection root."""
    root = tmp_path / "data" / "skills"
    trusted = tmp_path / "trusted"
    reference = trusted / "reference"
    reference.mkdir(parents=True)
    (reference / "SKILL.md").write_text(
        "---\nname: reference\ndescription: Use when reference.\n---\n", encoding="utf-8"
    )
    allowed = _skill(root, "org-1", "safe", "a" * 64)
    disabled = _skill(root, "org-1", "disabled", "b" * 64)
    other_profile = _skill(root, "org-1", "other-profile", "c" * 64)
    foreign = _skill(root, "org-2", "foreign", "d" * 64)
    assignments = [
        SkillAssignmentRecord.new(
            organization_id="org-1", installed_skill_id=allowed.id, agent_profile="triage"
        ),
        SkillAssignmentRecord.new(
            organization_id="org-1",
            installed_skill_id=disabled.id,
            agent_profile="triage",
            enabled=False,
        ),
        SkillAssignmentRecord.new(
            organization_id="org-1", installed_skill_id=other_profile.id, agent_profile="other"
        ),
        SkillAssignmentRecord.new(
            organization_id="org-2", installed_skill_id=foreign.id, agent_profile="triage"
        ),
    ]
    resolver = RepositorySkillResolver(
        trusted_registry=SkillRegistry(trusted),
        installed_root=root,
        repositories=_Repositories([allowed, disabled, other_profile, foreign], assignments),
    )

    roots = await resolver.enabled_roots("org-1", "triage")
    backend = _skill_backend(roots)
    sources = _skill_sources(roots)
    permissions = _skill_permissions(sources)
    assert permissions  # deny-write rules must build for every mounted Skill source
    assert all(rule.mode == "deny" for rule in permissions)
    agent = create_deep_agent(
        model=FakeListChatModel(responses=["unused"]),
        backend=backend,
        skills=sources,
        subagents=[],
    )
    stream = agent.astream(
        {"messages": [HumanMessage(content="inspect workload health")]}, stream_mode="updates"
    )
    update = await anext(stream)
    await stream.aclose()
    metadata = update["SkillsMiddleware.before_agent"]["skills_metadata"]
    discovered = {skill["name"] for skill in metadata}

    assert discovered == {"reference", "safe"}


async def test_repository_resolver_rejects_malicious_persisted_content_root(tmp_path: Path) -> None:
    """Would fail if a database row could point the Agent at content outside immutable tenant storage."""
    root = tmp_path / "data" / "skills"
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    skill = _skill(root, "org-1", "safe", "d" * 64)
    malicious = InstalledSkillRecord.new(
        organization_id="org-1",
        name="safe",
        version=skill.digest,
        digest=skill.digest,
        content_root=str(tmp_path / "outside"),
        installed_skill_id=skill.id,
    )
    assignment = SkillAssignmentRecord.new(
        organization_id="org-1", installed_skill_id=skill.id, agent_profile="triage"
    )
    resolver = RepositorySkillResolver(
        trusted_registry=SkillRegistry(trusted), installed_root=root, repositories=_Repositories([malicious], [assignment])
    )

    with pytest.raises(ValueError, match="content root"):
        await resolver.enabled_roots("org-1", "triage")


def test_windows_style_skill_root_uses_virtual_mount_paths() -> None:
    """A drive-qualified Skill root must map onto leading-slash virtual paths.

    Regression test for the Windows crash where `_skill_permissions` built
    `D:\\...\\skills/**`, which `FilesystemPermission` rejects because every
    pattern must start with ``/``. Sources, mount routes, and deny patterns
    must all live in the same leading-slash path space on every platform.
    """
    root = Path("D:/repo/skills")

    sources = _skill_sources([root])

    assert sources == ["/D:/repo/skills"]
    permissions = _skill_permissions(sources)
    assert permissions[0].paths == ["/D:/repo/skills/**"]
    assert permissions[0].mode == "deny"
    assert all(rule.operations == ["write"] for rule in permissions)
    backend = _skill_backend([root])
    assert "/D:/repo/skills/" in backend.routes

    # Native-style sources are normalized defensively before building rules.
    defensive = _skill_permissions(["D:\\repo\\skills"])
    assert defensive[0].paths == ["/D:/repo/skills/**"]
