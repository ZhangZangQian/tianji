from pathlib import Path

import pytest

from tianji_ops_agent.skills.registry import SkillRegistry


def _write_skill(path: Path, *, name: str = "pod-health") -> None:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Inspect Kubernetes workload health.\n---\n",
        encoding="utf-8",
    )


def test_load_returns_validated_skill_metadata(tmp_path: Path) -> None:
    """Would fail if administrator-provided Skill metadata were not validated and exposed."""
    skill_path = tmp_path / "pod-health"
    _write_skill(skill_path)

    metadata = SkillRegistry(tmp_path).load(skill_path)

    assert metadata.name == "pod-health"
    assert metadata.description == "Inspect Kubernetes workload health."
    assert metadata.path == skill_path


def test_enabled_roots_returns_only_configured_roots_for_assignment(tmp_path: Path) -> None:
    """Would fail if an organization/profile could discover an unassigned Skill root."""
    assigned = tmp_path / "assigned"
    unassigned = tmp_path / "unassigned"
    _write_skill(assigned / "pod-health")
    _write_skill(unassigned / "change-correlation")
    registry = SkillRegistry(
        tmp_path,
        assignments={("org-1", "triage"): (assigned,)},
    )

    assert registry.enabled_roots("org-1", "triage") == [assigned]
    assert registry.enabled_roots("org-2", "triage") == []


def test_load_rejects_skill_symlink_escaping_configured_root(tmp_path: Path) -> None:
    """Would fail if a Skill symlink could expose files outside administrator-controlled roots."""
    configured_root = tmp_path / "configured"
    configured_root.mkdir()
    outside_skill = tmp_path / "outside" / "pod-health"
    _write_skill(outside_skill)
    linked_skill = configured_root / "pod-health"
    linked_skill.symlink_to(outside_skill, target_is_directory=True)

    with pytest.raises(ValueError, match="escapes configured Skill root"):
        SkillRegistry(configured_root).load(linked_skill)


def test_load_rejects_nested_skill_symlink_escaping_configured_root(tmp_path: Path) -> None:
    """Would fail if a nested reference symlink could expose files outside the Skill root."""
    configured_root = tmp_path / "configured"
    skill_path = configured_root / "pod-health"
    _write_skill(skill_path)
    references = skill_path / "references"
    references.mkdir()
    outside_reference = tmp_path / "private-runbook.md"
    outside_reference.write_text("private", encoding="utf-8")
    (references / "runbook.md").symlink_to(outside_reference)

    with pytest.raises(ValueError, match="escapes configured Skill root"):
        SkillRegistry(configured_root).load(skill_path)


def test_load_rejects_missing_required_frontmatter(tmp_path: Path) -> None:
    """Would fail if an incomplete SKILL.md could enter model-visible discovery."""
    skill_path = tmp_path / "pod-health"
    skill_path.mkdir()
    (skill_path / "SKILL.md").write_text("# Pod health\n", encoding="utf-8")

    with pytest.raises(ValueError, match="name and description"):
        SkillRegistry(tmp_path).load(skill_path)
