"""Validation and assignment of administrator-managed Skill roots."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml


@dataclass(frozen=True)
class SkillMetadata:
    """Validated metadata from one administrator-installed Skill directory."""

    name: str
    description: str
    path: Path
    referenced_tools: frozenset[str]
    required_evidence: frozenset[str]
    stopping_conditions: tuple[str, ...]
    trigger_conditions: tuple[str, ...]
    non_trigger_conditions: tuple[str, ...]
    final_report_fields: tuple[str, ...]
    prohibited_assumptions: tuple[str, ...]


class SkillRegistry:
    """Expose only Skill roots explicitly configured by an administrator."""

    def __init__(
        self,
        configured_root: str | Path,
        *,
        assignments: Mapping[tuple[str, str], Sequence[str | Path]] | None = None,
    ) -> None:
        self._configured_root = Path(configured_root).resolve()
        self._assignments = {
            key: tuple(Path(root) for root in roots) for key, roots in (assignments or {}).items()
        }

    @property
    def configured_root(self) -> Path:
        """Return the sole filesystem boundary trusted for Skill discovery."""
        return self._configured_root

    def load(self, path: str | Path) -> SkillMetadata:
        """Load and validate one Skill without following links outside the configured root."""
        skill_path = Path(path)
        resolved_skill_path = self._resolve_within_root(skill_path)
        if not resolved_skill_path.is_dir():
            raise ValueError(f"Skill path is not a directory: {skill_path}")
        self._validate_skill_tree(skill_path)

        manifest_path = skill_path / "SKILL.md"
        resolved_manifest_path = self._resolve_within_root(manifest_path)
        if not resolved_manifest_path.is_file():
            raise ValueError(f"Skill directory has no SKILL.md: {skill_path}")

        document = resolved_manifest_path.read_text(encoding="utf-8")
        metadata = _parse_frontmatter(document)
        name = metadata.get("name")
        description = metadata.get("description")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(description, str)
            or not description.strip()
        ):
            raise ValueError("SKILL.md frontmatter must contain name and description")
        tools = _string_collection(metadata, "tools")
        evidence = _string_collection(metadata, "required_evidence")
        stopping_conditions = _string_collection(metadata, "stopping_conditions")
        return SkillMetadata(
            name=name.strip(),
            description=description.strip(),
            path=skill_path,
            referenced_tools=frozenset(tools),
            required_evidence=frozenset(evidence),
            stopping_conditions=tuple(stopping_conditions),
            trigger_conditions=_string_collection(metadata, "trigger_conditions"),
            non_trigger_conditions=_string_collection(metadata, "non_trigger_conditions"),
            final_report_fields=_string_collection(metadata, "final_report_fields"),
            prohibited_assumptions=_string_collection(metadata, "prohibited_assumptions"),
        )

    def enabled_roots(self, org_id: str, profile: str) -> list[Path]:
        """Return validated Skill collection roots enabled for an organization/profile."""
        roots = self._assignments.get((org_id, profile))
        if roots is None:
            roots = (self._configured_root,) if not self._assignments else ()

        enabled: list[Path] = []
        for root in roots:
            resolved_root = self._resolve_within_root(root)
            if not resolved_root.is_dir():
                raise ValueError(f"Configured Skill root is not a directory: {root}")
            skill_directories = sorted(
                (entry for entry in Path(root).iterdir() if entry.is_dir()),
                key=lambda entry: entry.name,
            )
            if not skill_directories:
                continue
            for skill_directory in skill_directories:
                self.load(skill_directory)
            enabled.append(Path(root))
        return enabled

    def _resolve_within_root(self, path: Path) -> Path:
        try:
            resolved = path.resolve(strict=True)
        except (FileNotFoundError, RuntimeError, OSError) as exc:
            raise ValueError(f"Skill path does not exist or cannot be resolved: {path}") from exc
        if not resolved.is_relative_to(self._configured_root):
            raise ValueError(f"Skill path escapes configured Skill root: {path}")
        return resolved

    def _validate_skill_tree(self, skill_path: Path) -> None:
        pending = [skill_path]
        visited_directories: set[Path] = set()
        while pending:
            entry = pending.pop()
            resolved = self._resolve_within_root(entry)
            if not resolved.is_dir() or resolved in visited_directories:
                continue
            visited_directories.add(resolved)
            try:
                pending.extend(entry.iterdir())
            except OSError as exc:
                raise ValueError(f"Skill path cannot be inspected: {entry}") from exc


class _InstalledSkill(Protocol):
    organization_id: str
    name: str
    digest: str
    content_root: str


class _Assignment(Protocol):
    organization_id: str
    installed_skill_id: str
    enabled: bool


class _InstalledSkills(Protocol):
    async def get(self, installed_skill_id: str) -> _InstalledSkill: ...


class _Assignments(Protocol):
    async def for_profile(self, organization_id: str, agent_profile: str) -> tuple[_Assignment, ...]: ...


class SkillRepositoryReader(Protocol):
    @property
    def installed_skills(self) -> _InstalledSkills: ...

    @property
    def skill_assignments(self) -> _Assignments: ...


class RepositorySkillResolver:
    """Resolve trusted and immutable persisted Skill roots for one tenant/profile."""

    def __init__(
        self,
        *,
        trusted_registry: SkillRegistry,
        installed_root: str | Path,
        repositories: SkillRepositoryReader,
    ) -> None:
        self._trusted_registry = trusted_registry
        self._installed_root = Path(installed_root).resolve()
        self._repositories = repositories

    async def enabled_roots(self, org_id: str, profile: str) -> list[Path]:
        roots = self._trusted_registry.enabled_roots(org_id, profile)
        assignments = await self._repositories.skill_assignments.for_profile(org_id, profile)
        for assignment in assignments:
            if not assignment.enabled or assignment.organization_id != org_id:
                continue
            installed = await self._repositories.installed_skills.get(assignment.installed_skill_id)
            if installed.organization_id != org_id:
                raise ValueError("installed Skill organization does not match assignment")
            expected = self._installed_root / org_id / installed.name / installed.digest
            try:
                resolved_expected = expected.resolve(strict=True)
                resolved_content = Path(installed.content_root).resolve(strict=True)
            except OSError as exc:
                raise ValueError("installed Skill content root cannot be resolved") from exc
            if resolved_expected != resolved_content or not resolved_content.is_relative_to(
                self._installed_root
            ):
                raise ValueError("installed Skill content root does not match immutable path")
            metadata = SkillRegistry(resolved_content.parent).load(resolved_content)
            if metadata.name != installed.name:
                raise ValueError("installed Skill metadata does not match stored name")
            roots.append(resolved_content)
        return roots


def _parse_frontmatter(document: str) -> dict[str, object]:
    lines = document.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    try:
        closing_index = next(
            index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"
        )
    except StopIteration:
        return {}
    loaded = yaml.safe_load("\n".join(lines[1:closing_index]))
    return loaded if isinstance(loaded, dict) else {}


def _string_collection(metadata: Mapping[str, object], field: str) -> tuple[str, ...]:
    """Validate optional manifest collections before package installation trusts them."""
    value = metadata.get(field)
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"SKILL.md frontmatter field {field} must be a list of non-empty strings")
    if field in {"tools", "required_evidence"} and any(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", item.strip()) is None for item in value
    ):
        raise ValueError(f"SKILL.md frontmatter field {field} contains an unsafe identifier")
    return tuple(item.strip() for item in value)
