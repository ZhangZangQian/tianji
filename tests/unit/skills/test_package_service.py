from __future__ import annotations

import asyncio
import errno
import io
import os
import shutil
import stat
import warnings
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

import tianji_ops_agent.skills.service as skill_service_module
from tianji_ops_agent.domain.models import Actor, AuditEvent
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry
from tianji_ops_agent.skills.service import InvalidSkillPackage, SkillService, _content_digest
from tianji_ops_agent.storage.repositories import (
    InstalledSkillDigestConflict,
    InstalledSkillRecord,
    SkillAssignmentRecord,
)


def zip_bytes(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


def _content_paths(root: Path) -> tuple[str, ...]:
    if not root.exists():
        return ()
    return tuple(sorted(path.relative_to(root).as_posix() for path in root.rglob("*")))


class _InstalledSkills:
    def __init__(
        self,
        records: tuple[InstalledSkillRecord, ...] | list[InstalledSkillRecord] = (),
        *,
        fail: _FailureHook | None = None,
    ) -> None:
        self.records = list(records)
        self._fail = fail

    async def add(self, skill: InstalledSkillRecord) -> None:
        if self._fail is not None:
            self._fail("installed_add", skill)
        self.records.append(skill)

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[InstalledSkillRecord, ...]:
        return tuple(
            sorted(
                (record for record in self.records if record.organization_id == organization_id),
                key=lambda record: (record.name, -record.created_at.timestamp(), record.digest),
            )
        )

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
    def __init__(
        self,
        records: tuple[SkillAssignmentRecord, ...] | list[SkillAssignmentRecord] = (),
        *,
        fail: _FailureHook | None = None,
    ) -> None:
        self.records = list(records)
        self._fail = fail

    async def add(self, assignment: SkillAssignmentRecord) -> None:
        if self._fail is not None:
            self._fail("new_assignment_add", assignment)
        self.records.append(assignment)

    async def update(self, assignment: SkillAssignmentRecord) -> None:
        if self._fail is not None:
            self._fail(
                "new_assignment_update" if assignment.enabled else "old_assignment_update", assignment
            )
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
    def __init__(self, events: tuple[object, ...] | list[object] = (), *, fail: _FailureHook | None = None) -> None:
        self.events = list(events)
        self._fail = fail

    async def append(self, event: object) -> object:
        if self._fail is not None:
            self._fail("audit_append", event)
        self.events.append(event)
        return event


class _FailureHook:
    def __init__(self, point: str | None = None) -> None:
        self.point = point

    def __call__(self, point: str, value: object) -> None:
        if point == self.point or (
            self.point == "upgrade_audit_append"
            and point == "audit_append"
            and isinstance(value, AuditEvent)
            and value.call.arguments.get("skill_action") == "upgrade"
        ):
            raise RuntimeError(f"forced {point} failure")


class _TransactionRepositories:
    def __init__(self, parent: _Repositories) -> None:
        self._parent = parent
        self._acquired_locks: list[asyncio.Lock] = []
        self.installed_skills = _InstalledSkills(parent.installed_skills.records, fail=parent._failure)
        self.skill_assignments = _Assignments(parent.skill_assignments.records, fail=parent._failure)
        self.audit = _Audit(parent.audit.events, fail=parent._failure)

    async def transaction_lock(self, key: str) -> None:
        lock = self._parent._locks.setdefault(key, asyncio.Lock())
        if lock.locked():
            self._parent.lock_waiting.set()
        await lock.acquire()
        self._acquired_locks.append(lock)
        self.installed_skills.records[:] = self._parent.installed_skills.records
        self.skill_assignments.records[:] = self._parent.skill_assignments.records
        self.audit.events[:] = self._parent.audit.events

    def release_locks(self) -> None:
        for lock in reversed(self._acquired_locks):
            lock.release()


class _Repositories:
    def __init__(self, *, fail_at: str | None = None) -> None:
        self._failure = _FailureHook(fail_at)
        self.installed_skills = _InstalledSkills(fail=self._failure)
        self.skill_assignments = _Assignments(fail=self._failure)
        self.audit = _Audit(fail=self._failure)
        self.transaction_count = 0
        self._locks: dict[str, asyncio.Lock] = {}
        self.lock_waiting = asyncio.Event()

    def _new_transaction(self) -> _TransactionRepositories:
        return _TransactionRepositories(self)

    async def _before_commit(self, transaction: _TransactionRepositories) -> None:
        del transaction

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_TransactionRepositories]:
        self.transaction_count += 1
        transaction = self._new_transaction()
        committed = False
        try:
            yield transaction
            await self._before_commit(transaction)
            committed = True
        finally:
            if committed:
                self.installed_skills.records[:] = transaction.installed_skills.records
                self.skill_assignments.records[:] = transaction.skill_assignments.records
                self.audit.events[:] = transaction.audit.events
            transaction.release_locks()


class _ConcurrentWinnerRepositories(_Repositories):
    """Simulate another transaction committing the same immutable version first."""

    def __init__(self) -> None:
        super().__init__()
        self._winner_committed = False
        self.race_enabled = False

        def race_on_add(point: str, value: object) -> None:
            if point != "installed_add" or self._winner_committed or not self.race_enabled:
                return
            assert isinstance(value, InstalledSkillRecord)
            self._winner_committed = True
            self.installed_skills.records.append(value)
            raise InstalledSkillDigestConflict("duplicate installed Skill digest")

        self._failure = race_on_add  # type: ignore[assignment]


class _CoordinatedFailureAudit(_Audit):
    def __init__(self, parent: _InFlightWinnerRepositories, events: list[object]) -> None:
        super().__init__(events)
        self._parent = parent

    async def append(self, event: object) -> object:
        if (
            self._parent.fail_upgrade_audit
            and isinstance(event, AuditEvent)
            and event.call.arguments.get("skill_action") == "upgrade"
        ):
            self._parent.failure_reached.set()
            await self._parent.allow_failure.wait()
            raise RuntimeError("forced coordinated upgrade audit failure")
        return await super().append(event)


class _InFlightWinnerTransaction(_TransactionRepositories):
    def __init__(self, parent: _InFlightWinnerRepositories) -> None:
        super().__init__(parent)
        self.audit = _CoordinatedFailureAudit(parent, parent.audit.events)


class _InFlightWinnerRepositories(_Repositories):
    def __init__(self) -> None:
        super().__init__()
        self.fail_upgrade_audit = False
        self.pause_install_commit = False
        self.failure_reached = asyncio.Event()
        self.allow_failure = asyncio.Event()
        self.winner_ready = asyncio.Event()
        self.allow_winner_commit = asyncio.Event()

    def _new_transaction(self) -> _TransactionRepositories:
        return _InFlightWinnerTransaction(self)

    async def _before_commit(self, transaction: _TransactionRepositories) -> None:
        new_events = transaction.audit.events[len(self.audit.events) :]
        if self.pause_install_commit and any(
            isinstance(event, AuditEvent)
            and event.call.arguments.get("skill_action") == "install"
            for event in new_events
        ):
            self.winner_ready.set()
            await self.allow_winner_commit.wait()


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
    repositories = _Repositories(fail_at="installed_add")
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    with pytest.raises(RuntimeError, match="forced installed_add failure"):
        await service.install_zip(
            org_id="org-1",
            archive=zip_bytes(
                {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n"}
            ),
            actor=admin_actor,
        )

    assert not (tmp_path / "data" / "skills" / "org-1" / "safe").exists()


async def test_install_treats_a_concurrent_nonempty_destination_rename_as_reuse(
    tmp_path: Path, admin_actor: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Would fail if a real directory-rename race escaped as generic OSError instead of reuse."""
    repositories = _Repositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    original_replace = os.replace
    raced = False

    def concurrent_replace(source: str | Path, destination: str | Path) -> None:
        nonlocal raced
        if not raced:
            raced = True
            shutil.copytree(source, destination)
            raise OSError(errno.ENOTEMPTY, "concurrent destination exists")
        original_replace(source, destination)

    monkeypatch.setattr(skill_service_module.os, "replace", concurrent_replace)
    installed = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n"}
        ),
        actor=admin_actor,
    )

    assert raced is True
    assert Path(installed.content_root).is_dir()
    assert repositories.installed_skills.records == [installed]


@pytest.mark.parametrize(
    "failure_point",
    ("installed_add", "old_assignment_update", "new_assignment_add", "upgrade_audit_append"),
)
async def test_upgrade_rolls_back_version_assignment_audit_and_new_content_on_transaction_failure(
    tmp_path: Path, admin_actor: Actor, failure_point: str
) -> None:
    """Would fail if any upgrade write escaped the repository transaction boundary."""
    repositories = _Repositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    versions_before = tuple(repositories.installed_skills.records)
    assignments_before = tuple(repositories.skill_assignments.records)
    audits_before = tuple(repositories.audit.events)
    paths_before = _content_paths(tmp_path / "data")
    repositories._failure.point = failure_point

    expected_failure = "audit_append" if failure_point == "upgrade_audit_append" else failure_point
    with pytest.raises(RuntimeError, match=f"forced {expected_failure} failure"):
        await service.upgrade(
            org_id="org-1",
            name="safe",
            archive=zip_bytes(
                {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
            ),
            profile="default",
            actor=admin_actor,
        )

    assert tuple(repositories.installed_skills.records) == versions_before
    assert tuple(repositories.skill_assignments.records) == assignments_before
    assert tuple(repositories.audit.events) == audits_before
    assert _content_paths(tmp_path / "data") == paths_before
    assert assignments_before[0].enabled is True


async def test_upgrade_rolls_back_when_reenabling_an_existing_target_assignment_fails(
    tmp_path: Path, admin_actor: Actor
) -> None:
    """Would fail if an existing disabled target assignment became enabled outside the transaction."""
    repositories = _Repositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    target_archive = zip_bytes(
        {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
    )
    target = await service.install_zip(org_id="org-1", archive=target_archive, actor=admin_actor)
    disabled_target = SkillAssignmentRecord.new(
        organization_id="org-1",
        installed_skill_id=target.id,
        agent_profile="default",
        enabled=False,
    )
    repositories.skill_assignments.records.append(disabled_target)
    versions_before = tuple(repositories.installed_skills.records)
    assignments_before = tuple(repositories.skill_assignments.records)
    audits_before = tuple(repositories.audit.events)
    paths_before = _content_paths(tmp_path / "data")
    repositories._failure.point = "new_assignment_update"

    with pytest.raises(RuntimeError, match="forced new_assignment_update failure"):
        await service.upgrade(
            org_id="org-1",
            name="safe",
            archive=target_archive,
            profile="default",
            actor=admin_actor,
        )

    assert tuple(repositories.installed_skills.records) == versions_before
    assert tuple(repositories.skill_assignments.records) == assignments_before
    assert tuple(repositories.audit.events) == audits_before
    assert _content_paths(tmp_path / "data") == paths_before


async def test_upgrade_uses_the_prepared_internal_package_path_not_public_install(
    skill_service: SkillService, admin_actor: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Would fail if upgrade re-entered the independently auditable install operation."""
    old = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await skill_service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    audits_before = len(skill_service.repositories.audit.events)

    async def forbidden_public_install(**_: object) -> InstalledSkillRecord:
        raise AssertionError("upgrade invoked public install_zip")

    monkeypatch.setattr(skill_service, "install_zip", forbidden_public_install)
    upgraded = await skill_service.upgrade(
        org_id="org-1",
        name="safe",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
        ),
        profile="default",
        actor=admin_actor,
    )

    assert upgraded.enabled is True
    events = skill_service.repositories.audit.events[audits_before:]
    assert len(events) == 1
    assert isinstance(events[0], AuditEvent)
    assert events[0].call.arguments["skill_action"] == "upgrade"
    installed = await skill_service.repositories.installed_skills.get(upgraded.installed_skill_id)
    assert events[0].call.arguments["previous_digest"] == old.digest
    assert events[0].call.arguments["new_digest"] == installed.digest


async def test_upgrade_retries_a_same_digest_winner_in_a_fresh_transaction(
    tmp_path: Path, admin_actor: Actor
) -> None:
    """Would fail if a duplicate digest returned after a partial first upgrade transaction."""
    repositories = _ConcurrentWinnerRepositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    transactions_before = repositories.transaction_count
    audits_before = len(repositories.audit.events)
    repositories.race_enabled = True

    upgraded = await service.upgrade(
        org_id="org-1",
        name="safe",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
        ),
        profile="default",
        actor=admin_actor,
    )

    assert repositories.transaction_count == transactions_before + 2
    assert len(repositories.installed_skills.records) == 2
    assert upgraded.enabled is True
    assignments = await repositories.skill_assignments.for_profile("org-1", "default")
    old_assignment = next(item for item in assignments if item.installed_skill_id == old.id)
    assert old_assignment.enabled is False
    events = repositories.audit.events[audits_before:]
    assert len(events) == 1
    assert isinstance(events[0], AuditEvent)
    assert events[0].call.arguments["skill_action"] == "upgrade"


async def test_failed_upgrade_preserves_an_in_flight_same_digest_winner_content(
    tmp_path: Path, admin_actor: Actor
) -> None:
    """Would fail if compensation deleted content before an already-running winner committed."""
    repositories = _InFlightWinnerRepositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    target_archive = zip_bytes(
        {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
    )
    repositories.fail_upgrade_audit = True
    repositories.pause_install_commit = True
    failed_upgrade = asyncio.create_task(
        service.upgrade(
            org_id="org-1",
            name="safe",
            archive=target_archive,
            profile="default",
            actor=admin_actor,
        )
    )
    await asyncio.wait_for(repositories.failure_reached.wait(), timeout=1.0)
    winner = asyncio.create_task(
        service.install_zip(org_id="org-1", archive=target_archive, actor=admin_actor)
    )
    winner_ready = asyncio.create_task(repositories.winner_ready.wait())
    lock_waiting = asyncio.create_task(repositories.lock_waiting.wait())
    done, pending = await asyncio.wait(
        {winner_ready, lock_waiting}, timeout=1.0, return_when=asyncio.FIRST_COMPLETED
    )
    assert done
    for task in pending:
        task.cancel()
    repositories.allow_failure.set()
    await asyncio.wait_for(repositories.winner_ready.wait(), timeout=1.0)
    repositories.allow_winner_commit.set()

    with pytest.raises(RuntimeError, match="forced coordinated upgrade audit failure"):
        await asyncio.wait_for(failed_upgrade, timeout=1.0)
    installed = await asyncio.wait_for(winner, timeout=1.0)
    assert Path(installed.content_root).is_dir()
    assert await repositories.installed_skills.find_by_digest(
        "org-1", "safe", installed.digest
    ) == installed


async def test_upgrade_rejects_an_unsafe_profile_before_any_durable_effect(
    tmp_path: Path, admin_actor: Actor
) -> None:
    """Would fail if profile validation happened after staging or version persistence."""
    repositories = _Repositories()
    service = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await service.enable(
        org_id="org-1", name="safe", digest=old.digest, profile="default", actor=admin_actor
    )
    versions_before = tuple(repositories.installed_skills.records)
    assignments_before = tuple(repositories.skill_assignments.records)
    audits_before = tuple(repositories.audit.events)
    paths_before = _content_paths(tmp_path / "data")

    with pytest.raises(InvalidSkillPackage, match="unsafe profile identifier"):
        await service.upgrade(
            org_id="org-1",
            name="safe",
            archive=zip_bytes(
                {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v2\n"}
            ),
            profile="../default",
            actor=admin_actor,
        )

    assert tuple(repositories.installed_skills.records) == versions_before
    assert tuple(repositories.skill_assignments.records) == assignments_before
    assert tuple(repositories.audit.events) == audits_before
    assert _content_paths(tmp_path / "data") == paths_before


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


async def test_enabling_older_version_after_upgrade_selects_only_that_root(
    skill_service: SkillService, admin_actor: Actor, tmp_path: Path
) -> None:
    """Would fail if enable left two same-name versions active or hid a disabled assignment ID."""
    first = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v1\n"}
        ),
        actor=admin_actor,
    )
    await skill_service.enable(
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
    duplicate = await skill_service.install_zip(
        org_id="org-1",
        archive=zip_bytes(
            {"safe/SKILL.md": b"---\nname: safe\ndescription: Use when safe.\n---\n# v3\n"}
        ),
        actor=admin_actor,
    )
    duplicate_assignment = SkillAssignmentRecord.new(
        organization_id="org-1",
        installed_skill_id=duplicate.id,
        agent_profile="default",
        enabled=True,
    )
    await skill_service.repositories.skill_assignments.add(duplicate_assignment)
    selected = await skill_service.enable(
        org_id="org-1", name="safe", digest=first.digest, profile="default", actor=admin_actor
    )

    assignments = await skill_service.repositories.skill_assignments.for_profile(
        "org-1", "default"
    )
    enabled = [assignment for assignment in assignments if assignment.enabled]
    projected = await skill_service.list_installed(
        org_id="org-1", profile="default", actor=admin_actor
    )
    projected_by_id = {version.id: version for version in projected}
    trusted_root = tmp_path / "trusted-skills"
    trusted_root.mkdir()
    resolver = RepositorySkillResolver(
        trusted_registry=SkillRegistry(trusted_root),
        installed_root=tmp_path / "data" / "skills",
        repositories=skill_service.repositories,
    )

    assert enabled == [selected]
    assert disabled.enabled is False
    assert upgraded.installed_skill_id != first.id
    assert projected_by_id[first.id].enabled is True
    assert projected_by_id[first.id].assignment_id == selected.id
    assert projected_by_id[upgraded.installed_skill_id].enabled is False
    assert projected_by_id[upgraded.installed_skill_id].assignment_id == upgraded.id
    assert projected_by_id[duplicate.id].enabled is False
    assert projected_by_id[duplicate.id].assignment_id == duplicate_assignment.id
    assert await resolver.enabled_roots("org-1", "default") == [Path(first.content_root)]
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
    repositories = skill_service.repositories
    versions_before = tuple(repositories.installed_skills.records)
    assignments_before = tuple(repositories.skill_assignments.records)
    audits_before = tuple(repositories.audit.events)
    data_root = Path(safe.content_root).parents[3]
    content_before = _content_paths(data_root)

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
    assert tuple(repositories.installed_skills.records) == versions_before
    assert tuple(repositories.skill_assignments.records) == assignments_before
    assert tuple(repositories.audit.events) == audits_before
    assert _content_paths(data_root) == content_before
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
