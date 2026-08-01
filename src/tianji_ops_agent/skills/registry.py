"""Validation and assignment of administrator-managed Skill roots."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class SkillMetadata:
    """Validated metadata from one administrator-installed Skill directory."""

    name: str
    description: str
    path: Path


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
        return SkillMetadata(name=name.strip(), description=description.strip(), path=skill_path)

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
