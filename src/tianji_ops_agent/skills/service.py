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
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Protocol

from tianji_ops_agent.domain.models import Actor, AuditEvent, Scope, ToolCall, ToolResult
from tianji_ops_agent.skills.registry import SkillMetadata, SkillRegistry
from tianji_ops_agent.storage.repositories import (
    InstalledSkillDigestConflict,
    InstalledSkillRecord,
    SkillAssignmentRecord,
)

MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 200
MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
_MAX_CONCURRENT_PERSISTENCE_ATTEMPTS = 2
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AGENT_TOOLS = frozenset(
    {"discover", "resource_query", "telemetry_query", "change_query", "resource_change", "shell_run"}
)


class InvalidSkillPackage(ValueError):
    """Raised when an upload cannot safely become an installed Skill version."""

    def __init__(
        self,
        message: str = "",
        *,
        message_key: str | None = None,
        message_params: Mapping[str, object] | None = None,
    ) -> None:
        self.message_key = message_key
        self.message_params = dict(message_params or {})
        super().__init__(message or message_key or "invalid skill package")


class UnknownSkillVersion(KeyError):
    """Raised when an assignment refers to no installed content digest."""

    def __init__(
        self,
        message: str = "",
        *,
        message_key: str | None = None,
        message_params: Mapping[str, object] | None = None,
    ) -> None:
        self.message_key = message_key
        self.message_params = dict(message_params or {})
        super().__init__(message or message_key or "unknown skill version")


class _InstalledSkills(Protocol):
    async def add(self, skill: InstalledSkillRecord) -> None: ...

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[InstalledSkillRecord, ...]: ...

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

    async def transaction_lock(self, key: str) -> None: ...

    def transaction(self) -> AbstractAsyncContextManager[SkillRepositories]: ...


@dataclass(frozen=True)
class _PreparedSkillPackage:
    """A fully validated, temporary immutable Skill tree ready for durable staging."""

    directory: Path
    record: InstalledSkillRecord
    destination: Path


@dataclass
class _StagedContent:
    """Track filesystem content this invocation can safely compensate after rollback."""

    created_by_invocation: bool = False


@dataclass(frozen=True)
class ManagedSkillVersion:
    id: str
    name: str
    digest: str
    version: str
    description: str
    created_at: datetime
    enabled: bool
    assignment_id: str | None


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
        with self._prepare_package(org_id=org_id, archive=archive) as prepared:
            return await self._install_prepared(prepared, actor=actor)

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
        self._validate_actor(org_id, actor)
        self._validate_identifier(org_id, kind="organization")
        self._validate_identifier(profile, kind="profile")
        self._validate_name(name)
        with self._prepare_package(
            org_id=org_id, archive=archive, expected_name=name
        ) as prepared:
            return await self._upgrade_prepared(prepared, profile=profile, actor=actor)

    async def list_installed(
        self, *, org_id: str, profile: str, actor: Actor
    ) -> tuple[ManagedSkillVersion, ...]:
        self._validate_actor(org_id, actor)
        self._validate_identifier(org_id, kind="organization")
        self._validate_identifier(profile, kind="profile")
        installed = await self.repositories.installed_skills.list_for_organization(org_id)
        assignments = await self.repositories.skill_assignments.for_profile(org_id, profile)
        installed_by_id = {record.id: record for record in installed}
        assignments_by_installed_id: dict[str, SkillAssignmentRecord] = {}
        for assignment in assignments:
            if assignment.organization_id != org_id:
                raise InvalidSkillPackage(
                    "assignment organization does not match requested organization",
                    message_key="skills.assignment_org_mismatch",
                )
            if assignment.installed_skill_id not in installed_by_id:
                raise InvalidSkillPackage(
                    "assignment references unknown installed Skill version",
                    message_key="skills.assignment_unknown_version",
                )
            assignments_by_installed_id[assignment.installed_skill_id] = assignment
        return tuple(
            ManagedSkillVersion(
                id=record.id,
                name=record.name,
                digest=record.digest,
                version=record.version,
                description=_managed_skill_description(record),
                created_at=record.created_at,
                enabled=(assignment.enabled if assignment is not None else False),
                assignment_id=(assignment.id if assignment is not None else None),
            )
            for record in installed
            for assignment in (assignments_by_installed_id.get(record.id),)
        )

    @contextmanager
    def _prepare_package(
        self, *, org_id: str, archive: bytes, expected_name: str | None = None
    ) -> Iterator[_PreparedSkillPackage]:
        """Extract and validate an archive without creating content or repository state."""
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
            if expected_name is not None and metadata.name != expected_name:
                raise InvalidSkillPackage(
                    "upgrade path Skill name does not match archive",
                    message_key="skills.upgrade_name_mismatch",
                )
            digest = _content_digest(skill_directory)
            destination = self._content_root(org_id, metadata.name, digest)
            yield _PreparedSkillPackage(
                directory=skill_directory,
                record=InstalledSkillRecord.new(
                    organization_id=org_id,
                    name=metadata.name,
                    version=digest,
                    digest=digest,
                    content_root=str(destination),
                    metadata={
                        "description": metadata.description,
                        "tools": sorted(metadata.referenced_tools),
                    },
                ),
                destination=destination,
            )

    async def _install_prepared(
        self, prepared: _PreparedSkillPackage, *, actor: Actor
    ) -> InstalledSkillRecord:
        staged_content = _StagedContent()
        for attempt in range(_MAX_CONCURRENT_PERSISTENCE_ATTEMPTS):
            try:
                async with self.repositories.transaction() as repositories:
                    await repositories.transaction_lock(_digest_lock_key(prepared.record))
                    installed, already_persisted = await self._persist_prepared_in_transaction(
                        prepared, repositories, staged_content
                    )
                    await self._audit(
                        "install",
                        actor,
                        installed.digest if already_persisted else None,
                        installed.digest,
                        repositories,
                    )
                    return installed
            except InstalledSkillDigestConflict:
                if attempt + 1 < _MAX_CONCURRENT_PERSISTENCE_ATTEMPTS:
                    continue
                await self._compensate_created_content(prepared, staged_content=staged_content)
                raise
            except Exception:
                await self._compensate_created_content(prepared, staged_content=staged_content)
                raise
        raise AssertionError("bounded installation retry loop exhausted without a result")

    async def _upgrade_prepared(
        self, prepared: _PreparedSkillPackage, *, profile: str, actor: Actor
    ) -> SkillAssignmentRecord:
        """Persist and switch one named Skill version as one repository transaction."""
        staged_content = _StagedContent()
        for attempt in range(_MAX_CONCURRENT_PERSISTENCE_ATTEMPTS):
            try:
                async with self.repositories.transaction() as repositories:
                    await repositories.transaction_lock(
                        _assignment_lock_key(
                            prepared.record.organization_id,
                            profile,
                            prepared.record.name,
                        )
                    )
                    await repositories.transaction_lock(_digest_lock_key(prepared.record))
                    installed, _ = await self._persist_prepared_in_transaction(
                        prepared, repositories, staged_content
                    )
                    assignment, previous_digest = await self._switch_assignment_in_transaction(
                        repositories=repositories,
                        org_id=installed.organization_id,
                        name=installed.name,
                        installed=installed,
                        profile=profile,
                    )
                    await self._audit(
                        "upgrade", actor, previous_digest, installed.digest, repositories
                    )
                    return assignment
            except InstalledSkillDigestConflict:
                if attempt + 1 < _MAX_CONCURRENT_PERSISTENCE_ATTEMPTS:
                    continue
                await self._compensate_created_content(prepared, staged_content=staged_content)
                raise
            except Exception:
                await self._compensate_created_content(prepared, staged_content=staged_content)
                raise
        raise AssertionError("bounded upgrade retry loop exhausted without a result")

    async def _persist_prepared_in_transaction(
        self,
        prepared: _PreparedSkillPackage,
        repositories: SkillRepositories,
        staged_content: _StagedContent,
    ) -> tuple[InstalledSkillRecord, bool]:
        """Resolve or add one immutable version through the current transaction only."""
        record = prepared.record
        existing = await repositories.installed_skills.find_by_digest(
            record.organization_id, record.name, record.digest
        )
        if existing is not None:
            return existing, True
        created_content = _install_atomically(prepared.directory, prepared.destination)
        staged_content.created_by_invocation = staged_content.created_by_invocation or created_content
        await repositories.installed_skills.add(record)
        return record, False

    async def _switch_assignment_in_transaction(
        self,
        *,
        repositories: SkillRepositories,
        org_id: str,
        name: str,
        installed: InstalledSkillRecord,
        profile: str,
    ) -> tuple[SkillAssignmentRecord, str | None]:
        assignments = await repositories.skill_assignments.for_profile(org_id, profile)
        current = next(
            (assignment for assignment in assignments if assignment.installed_skill_id == installed.id), None
        )
        previous = await _enabled_assignments_for_name(
            assignments,
            installed_skills=repositories.installed_skills,
            name=name,
            exclude_id=installed.id,
        )
        if previous:
            previous_digest = (
                await repositories.installed_skills.get(previous[0].installed_skill_id)
            ).digest
            for assignment in previous:
                await repositories.skill_assignments.update(assignment.with_enabled(False))
        elif current is not None and current.enabled:
            previous_digest = installed.digest
        else:
            previous_digest = None
        if current is None:
            current = SkillAssignmentRecord.new(
                organization_id=org_id,
                installed_skill_id=installed.id,
                agent_profile=profile,
                enabled=True,
            )
            await repositories.skill_assignments.add(current)
        elif not current.enabled:
            current = current.with_enabled(True)
            await repositories.skill_assignments.update(current)
        return current, previous_digest

    async def _compensate_created_content(
        self, prepared: _PreparedSkillPackage, *, staged_content: _StagedContent
    ) -> None:
        """Remove only this call's staged tree after verifying that no winner owns it."""
        if not staged_content.created_by_invocation:
            return
        async with self.repositories.transaction() as repositories:
            await repositories.transaction_lock(_digest_lock_key(prepared.record))
            winner = await repositories.installed_skills.find_by_digest(
                prepared.record.organization_id,
                prepared.record.name,
                prepared.record.digest,
            )
            if winner is None:
                _remove_if_empty_or_owned(prepared.destination, stop_at=self._data_root)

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
        async with self.repositories.transaction() as repositories:
            await repositories.transaction_lock(_assignment_lock_key(org_id, profile, name))
            installed = await repositories.installed_skills.find_by_digest(org_id, name, digest)
            if installed is None:
                raise UnknownSkillVersion(
                    f"unknown Skill version: {name}/{digest}",
                    message_key="skills.unknown_version_named",
                    message_params={"name": f"{name}/{digest}"},
                )
            if enabled:
                current, previous_digest = await self._switch_assignment_in_transaction(
                    repositories=repositories,
                    org_id=org_id,
                    name=name,
                    installed=installed,
                    profile=profile,
                )
            else:
                assignments = await repositories.skill_assignments.for_profile(org_id, profile)
                selected = next(
                    (item for item in assignments if item.installed_skill_id == installed.id), None
                )
                previous_digest = (
                    installed.digest if selected is not None and selected.enabled else None
                )
                if selected is None:
                    current = SkillAssignmentRecord.new(
                        organization_id=org_id,
                        installed_skill_id=installed.id,
                        agent_profile=profile,
                        enabled=False,
                    )
                    await repositories.skill_assignments.add(current)
                elif selected.enabled:
                    current = selected.with_enabled(False)
                    await repositories.skill_assignments.update(current)
                else:
                    current = selected
            await self._audit(
                "enable" if enabled else "disable",
                actor,
                previous_digest,
                digest if enabled else None,
                repositories,
            )
            return current

    def _content_root(self, org_id: str, name: str, digest: str) -> Path:
        target = self._data_root / "skills" / org_id / name / digest
        if not target.is_relative_to(self._data_root):
            raise InvalidSkillPackage("unsafe install destination", message_key="skills.unsafe_destination")
        return target

    def _validate_metadata(self, metadata: SkillMetadata, *, expected_name: str) -> None:
        self._validate_name(metadata.name)
        if metadata.name != expected_name:
            raise InvalidSkillPackage("Skill name must match its top-level directory", message_key="skills.name_mismatch")
        unknown_tools = metadata.referenced_tools - _AGENT_TOOLS
        if unknown_tools:
            raise InvalidSkillPackage(
                f"Skill references unregistered tools: {sorted(unknown_tools)}",
                message_key="skills.unregistered_tools",
                message_params={"tools": ", ".join(sorted(unknown_tools))},
            )

    @staticmethod
    def _validate_actor(org_id: str, actor: Actor) -> None:
        if actor.organization_id != org_id or "admin" not in actor.roles:
            raise PermissionError("administrator Actor for this organization is required")

    @staticmethod
    def _validate_identifier(value: str, *, kind: str) -> None:
        if _IDENTIFIER.fullmatch(value) is None:
            raise InvalidSkillPackage(
                f"unsafe {kind} identifier",
                message_key="skills.unsafe_identifier",
                message_params={"kind": kind},
            )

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


async def _enabled_assignments_for_name(
    assignments: Iterable[SkillAssignmentRecord],
    *,
    installed_skills: _InstalledSkills,
    name: str,
    exclude_id: str,
) -> tuple[SkillAssignmentRecord, ...]:
    enabled: list[SkillAssignmentRecord] = []
    for assignment in assignments:
        if not assignment.enabled or assignment.installed_skill_id == exclude_id:
            continue
        installed = await installed_skills.get(assignment.installed_skill_id)
        if installed.name == name:
            enabled.append(assignment)
    return tuple(enabled)


def _digest_lock_key(record: InstalledSkillRecord) -> str:
    return f"skill-content:{record.organization_id}:{record.name}:{record.digest}"


def _assignment_lock_key(organization_id: str, profile: str, name: str) -> str:
    return f"skill-assignment:{organization_id}:{profile}:{name}"


def _managed_skill_description(record: InstalledSkillRecord) -> str:
    description = record.metadata.get("description")
    return description if isinstance(description, str) else ""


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
        except OSError:
            if destination.is_dir():
                return False
            raise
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
