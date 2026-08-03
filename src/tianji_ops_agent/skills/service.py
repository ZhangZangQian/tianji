"""Safe, content-addressed administration of organization Skill packages."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager, suppress
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Protocol

from tianji_ops_agent.domain.models import Actor, AuditEvent, Scope, ToolCall, ToolResult
from tianji_ops_agent.skills.registry import SkillMetadata, SkillRegistry
from tianji_ops_agent.storage.repositories import InstalledSkillRecord, SkillAssignmentRecord

MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 200
MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AGENT_TOOLS = frozenset(
    {"discover", "resource_query", "telemetry_query", "change_query", "resource_change", "shell_run"}
)


class InvalidSkillPackage(ValueError):
    """Raised when an upload cannot safely become an installed Skill version."""


class UnknownSkillVersion(KeyError):
    """Raised when an assignment refers to no installed content digest."""


class _InstalledSkills(Protocol):
    async def add(self, skill: InstalledSkillRecord) -> None: ...

    async def find_by_digest(
        self, organization_id: str, name: str, digest: str
    ) -> InstalledSkillRecord | None: ...

    async def get(self, installed_skill_id: str) -> InstalledSkillRecord: ...


class _Assignments(Protocol):
    async def add(self, assignment: SkillAssignmentRecord) -> None: ...

    async def update(self, assignment: SkillAssignmentRecord) -> None: ...

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]: ...


class _Audit(Protocol):
    async def append(self, event: AuditEvent) -> object: ...


class SkillRepositories(Protocol):
    @property
    def installed_skills(self) -> _InstalledSkills: ...

    @property
    def skill_assignments(self) -> _Assignments: ...

    @property
    def audit(self) -> _Audit: ...

    def transaction(self) -> AbstractAsyncContextManager[SkillRepositories]: ...


class SkillService:
    """Validate, atomically install, and assign immutable administrator Skill versions."""

    def __init__(self, *, data_root: str | Path, repositories: SkillRepositories) -> None:
        self._data_root = Path(data_root).resolve()
        self.repositories = repositories

    async def install_zip(
        self, *, org_id: str, archive: bytes, actor: Actor
    ) -> InstalledSkillRecord:
        self._validate_actor(org_id, actor)
        self._validate_identifier(org_id, kind="organization")
        members = _validated_members(archive)
        with tempfile.TemporaryDirectory(prefix="skill-validate-") as temporary:
            unpack_root = Path(temporary)
            _extract_members(archive, members, unpack_root)
            top_level = _skill_top_level(members)
            skill_directory = unpack_root / top_level
            try:
                metadata = SkillRegistry(unpack_root).load(skill_directory)
            except ValueError as exc:
                raise InvalidSkillPackage(str(exc)) from exc
            self._validate_metadata(metadata, expected_name=top_level)
            digest = _content_digest(skill_directory)
            destination = self._content_root(org_id, metadata.name, digest)
            record = InstalledSkillRecord.new(
                organization_id=org_id,
                name=metadata.name,
                version=digest,
                digest=digest,
                content_root=str(destination),
                metadata={"description": metadata.description, "tools": sorted(metadata.referenced_tools)},
            )
            created_content = False
            try:
                async with self.repositories.transaction() as repositories:
                    existing = await repositories.installed_skills.find_by_digest(
                        org_id, metadata.name, digest
                    )
                    if existing is not None:
                        await self._audit("install", actor, existing.digest, existing.digest, repositories)
                        return existing
                    created_content = _install_atomically(skill_directory, destination)
                    await repositories.installed_skills.add(record)
                    await self._audit("install", actor, None, record.digest, repositories)
            except Exception:
                concurrent = await self.repositories.installed_skills.find_by_digest(
                    org_id, metadata.name, digest
                )
                if concurrent is not None:
                    return concurrent
                if created_content:
                    _remove_if_empty_or_owned(destination, stop_at=self._data_root)
                raise
        return record

    async def enable(
        self, *, org_id: str, name: str, digest: str, profile: str, actor: Actor
    ) -> SkillAssignmentRecord:
        return await self._set_assignment(
            org_id=org_id,
            name=name,
            digest=digest,
            profile=profile,
            enabled=True,
            actor=actor,
        )

    async def disable(
        self, *, org_id: str, name: str, digest: str, profile: str, actor: Actor
    ) -> SkillAssignmentRecord:
        return await self._set_assignment(
            org_id=org_id,
            name=name,
            digest=digest,
            profile=profile,
            enabled=False,
            actor=actor,
        )

    async def upgrade(
        self, *, org_id: str, name: str, archive: bytes, profile: str, actor: Actor
    ) -> SkillAssignmentRecord:
        self._validate_name(name)
        archive_name = _archive_skill_name(archive)
        if archive_name != name:
            raise InvalidSkillPackage("upgrade path Skill name does not match archive")
        installed = await self.install_zip(org_id=org_id, archive=archive, actor=actor)
        assignments = await self.repositories.skill_assignments.for_profile(org_id, profile)
        previous = await _enabled_assignment_for_name(
            assignments, installed_skills=self.repositories.installed_skills, name=name, exclude_id=installed.id
        )
        previous_digest = (
            (await self.repositories.installed_skills.get(previous.installed_skill_id)).digest
            if previous is not None
            else None
        )
        if previous is not None:
            await self.repositories.skill_assignments.update(previous.with_enabled(False))
        assignment = await self._set_assignment(
            org_id=org_id,
            name=installed.name,
            digest=installed.digest,
            profile=profile,
            enabled=True,
            actor=actor,
        )
        await self._audit(
            "upgrade", actor, previous_digest, installed.digest
        )
        return assignment

    async def _set_assignment(
        self,
        *,
        org_id: str,
        name: str,
        digest: str,
        profile: str,
        enabled: bool,
        actor: Actor,
    ) -> SkillAssignmentRecord:
        self._validate_actor(org_id, actor)
        self._validate_identifier(profile, kind="profile")
        self._validate_name(name)
        installed = await self.repositories.installed_skills.find_by_digest(org_id, name, digest)
        if installed is None:
            raise UnknownSkillVersion(f"unknown Skill version: {name}/{digest}")
        assignments = await self.repositories.skill_assignments.for_profile(org_id, profile)
        current = next((item for item in assignments if item.installed_skill_id == installed.id), None)
        previous_digest = installed.digest if current is not None and current.enabled else None
        if current is None:
            current = SkillAssignmentRecord.new(
                organization_id=org_id,
                installed_skill_id=installed.id,
                agent_profile=profile,
                enabled=enabled,
            )
            await self.repositories.skill_assignments.add(current)
        elif current.enabled != enabled:
            current = current.with_enabled(enabled)
            await self.repositories.skill_assignments.update(current)
        await self._audit(
            "enable" if enabled else "disable",
            actor,
            previous_digest,
            digest if enabled else None,
        )
        return current

    def _content_root(self, org_id: str, name: str, digest: str) -> Path:
        target = self._data_root / "skills" / org_id / name / digest
        if not target.is_relative_to(self._data_root):
            raise InvalidSkillPackage("unsafe install destination")
        return target

    def _validate_metadata(self, metadata: SkillMetadata, *, expected_name: str) -> None:
        self._validate_name(metadata.name)
        if metadata.name != expected_name:
            raise InvalidSkillPackage("Skill name must match its top-level directory")
        unknown_tools = metadata.referenced_tools - _AGENT_TOOLS
        if unknown_tools:
            raise InvalidSkillPackage(f"Skill references unregistered tools: {sorted(unknown_tools)}")

    @staticmethod
    def _validate_actor(org_id: str, actor: Actor) -> None:
        if actor.organization_id != org_id or "admin" not in actor.roles:
            raise PermissionError("administrator Actor for this organization is required")

    @staticmethod
    def _validate_identifier(value: str, *, kind: str) -> None:
        if _IDENTIFIER.fullmatch(value) is None:
            raise InvalidSkillPackage(f"unsafe {kind} identifier")

    @staticmethod
    def _validate_name(name: str) -> None:
        if _SKILL_NAME.fullmatch(name) is None:
            raise InvalidSkillPackage("unsafe Skill name")

    async def _audit(
        self,
        action: str,
        actor: Actor,
        previous_digest: str | None,
        new_digest: str | None,
        repositories: SkillRepositories | None = None,
    ) -> None:
        recorded_at = datetime.now(UTC)
        event = AuditEvent(
            call=ToolCall(
                id=f"skill-admin-{hashlib.sha256(f'{action}:{recorded_at.isoformat()}'.encode()).hexdigest()}",
                name="resource_change",
                arguments={
                    "skill_action": action,
                    "previous_digest": previous_digest,
                    "new_digest": new_digest,
                    "timestamp": recorded_at.isoformat(),
                },
                actor=actor,
                scope=Scope(organization_id=actor.organization_id),
                source="interactive",
                policy_profile="admin-skill-management",
            ),
            outcome="completed",
            result=ToolResult.succeeded(summary=f"Skill {action} completed."),
            recorded_at=recorded_at,
        )
        await (repositories or self.repositories).audit.append(event)


def _archive_skill_name(archive: bytes) -> str:
    members = _validated_members(archive)
    with tempfile.TemporaryDirectory(prefix="skill-inspect-") as temporary:
        root = Path(temporary)
        _extract_members(archive, members, root)
        top_level = _skill_top_level(members)
        try:
            metadata = SkillRegistry(root).load(root / top_level)
        except ValueError as exc:
            raise InvalidSkillPackage(str(exc)) from exc
        return metadata.name


def _validated_members(archive: bytes) -> tuple[zipfile.ZipInfo, ...]:
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise InvalidSkillPackage("archive exceeds 2 MiB")
    try:
        with zipfile.ZipFile(BytesIO(archive)) as source:
            members = tuple(source.infolist())
    except zipfile.BadZipFile as exc:
        raise InvalidSkillPackage("invalid ZIP archive") from exc
    if not members:
        raise InvalidSkillPackage("archive is empty")
    if len(members) > MAX_ARCHIVE_ENTRIES:
        raise InvalidSkillPackage("archive has too many entries")
    paths: dict[PurePosixPath, zipfile.ZipInfo] = {}
    canonical_prefixes: dict[PurePosixPath, PurePosixPath] = {}
    total_compressed = 0
    total_uncompressed = 0
    for info in members:
        path = _safe_member_path(info)
        canonical = _canonical_member_path(path)
        if canonical in paths:
            raise InvalidSkillPackage("duplicate archive path")
        for depth in range(1, len(path.parts) + 1):
            raw_prefix = PurePosixPath(*path.parts[:depth])
            canonical_prefix = _canonical_member_path(raw_prefix)
            existing_prefix = canonical_prefixes.setdefault(canonical_prefix, raw_prefix)
            if existing_prefix != raw_prefix:
                raise InvalidSkillPackage("duplicate archive path")
        paths[canonical] = info
        total_compressed += info.compress_size
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise InvalidSkillPackage("archive uncompressed size exceeds limit")
        if info.compress_size == 0 and info.file_size > 0:
            raise InvalidSkillPackage("archive compression ratio exceeds limit")
        if info.compress_size and info.file_size > info.compress_size * MAX_COMPRESSION_RATIO:
            raise InvalidSkillPackage("archive compression ratio exceeds limit")
    if total_compressed > MAX_ARCHIVE_BYTES:
        raise InvalidSkillPackage("archive compressed size exceeds limit")
    if total_compressed and total_uncompressed > total_compressed * MAX_COMPRESSION_RATIO:
        raise InvalidSkillPackage("archive compression ratio exceeds limit")
    for path in paths:
        if any(parent in paths and parent != path for parent in path.parents):
            parent = next(parent for parent in path.parents if parent in paths)
            parent_entry = paths[parent]
            if not parent_entry.is_dir():
                raise InvalidSkillPackage("colliding archive paths")
    _skill_top_level(members)
    return members


def _safe_member_path(info: zipfile.ZipInfo) -> PurePosixPath:
    raw = info.filename
    path = PurePosixPath(raw)
    mode = info.external_attr >> 16
    if (
        not raw
        or "\\" in raw
        or "\x00" in raw
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or stat.S_ISLNK(mode)
        or (stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR})
    ):
        raise InvalidSkillPackage("unsafe archive path")
    return path


def _canonical_member_path(path: PurePosixPath) -> PurePosixPath:
    return PurePosixPath(*(unicodedata.normalize("NFC", part).casefold() for part in path.parts))


def _skill_top_level(members: Iterable[zipfile.ZipInfo]) -> str:
    paths = tuple(_safe_member_path(member) for member in members)
    top_levels = {path.parts[0] for path in paths}
    if len(top_levels) != 1:
        raise InvalidSkillPackage("archive must contain exactly one top-level Skill directory")
    name = next(iter(top_levels))
    if not any(path == PurePosixPath(name, "SKILL.md") for path in paths):
        raise InvalidSkillPackage("archive must contain SKILL.md")
    return name


def _extract_members(archive: bytes, members: Iterable[zipfile.ZipInfo], destination: Path) -> None:
    with zipfile.ZipFile(BytesIO(archive)) as source:
        for info in members:
            relative = _safe_member_path(info)
            target = destination / relative
            if not target.is_relative_to(destination):
                raise InvalidSkillPackage("unsafe archive path")
            try:
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(info) as input_file, target.open("xb") as output_file:
                    shutil.copyfileobj(input_file, output_file)
            except (FileExistsError, IsADirectoryError, NotADirectoryError, OSError) as exc:
                raise InvalidSkillPackage("archive extraction path collision") from exc


def _content_digest(skill_directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(skill_directory.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(skill_directory).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        if path.is_file():
            digest.update(b"F")
            digest.update(path.stat().st_size.to_bytes(8, "big"))
            with path.open("rb") as content:
                for chunk in iter(lambda: content.read(64 * 1024), b""):
                    digest.update(chunk)
        else:
            digest.update(b"D")
            digest.update((0).to_bytes(8, "big"))
    return digest.hexdigest()


async def _enabled_assignment_for_name(
    assignments: Iterable[SkillAssignmentRecord],
    *,
    installed_skills: _InstalledSkills,
    name: str,
    exclude_id: str,
) -> SkillAssignmentRecord | None:
    for assignment in assignments:
        if not assignment.enabled or assignment.installed_skill_id == exclude_id:
            continue
        installed = await installed_skills.get(assignment.installed_skill_id)
        if installed.name == name:
            return assignment
    return None


def _install_atomically(source: Path, destination: Path) -> bool:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        return False
    temporary = Path(tempfile.mkdtemp(prefix=".install-", dir=destination.parent))
    staged = temporary / source.name
    try:
        shutil.copytree(source, staged, symlinks=False)
        try:
            os.replace(staged, destination)
        except FileExistsError:
            return False
        return True
    finally:
        with suppress(FileNotFoundError):
            shutil.rmtree(temporary)


def _remove_if_empty_or_owned(destination: Path, *, stop_at: Path) -> None:
    with suppress(FileNotFoundError):
        shutil.rmtree(destination)
    parent = destination.parent
    while parent != stop_at:
        try:
            parent.rmdir()
        except OSError:
            return
        parent = parent.parent
