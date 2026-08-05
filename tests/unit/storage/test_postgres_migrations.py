from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from tianji_ops_agent.storage.postgres import PostgresDatabase


class _Cursor:
    async def fetchone(self) -> None:
        return None


class _MigrationConnection:
    def __init__(self, name: str, lock: asyncio.Lock, events: list[str]) -> None:
        self._name = name
        self._lock = lock
        self._events = events

    async def execute(
        self,
        query: str,
        params: object = None,
        *,
        prepare: bool | None = None,
    ) -> _Cursor:
        del params, prepare
        normalized = " ".join(query.split())
        if "pg_advisory_lock" in normalized:
            await self._lock.acquire()
            self._events.append(f"{self._name}:locked")
            return _Cursor()
        if "pg_advisory_unlock" in normalized:
            self._events.append(f"{self._name}:unlocked")
            self._lock.release()
            return _Cursor()
        self._events.append(f"{self._name}:{normalized}")
        await asyncio.sleep(0)
        return _Cursor()

    @asynccontextmanager
    async def transaction(self) -> Any:
        self._events.append(f"{self._name}:begin")
        try:
            yield
        finally:
            self._events.append(f"{self._name}:commit")


class _MigrationPool:
    def __init__(self, connection: _MigrationConnection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def connection(self) -> Any:
        yield self._connection


async def test_concurrent_migration_startup_is_serialized_on_one_session_lock(
    tmp_path: Path,
) -> None:
    """Would fail if two production starters could execute DDL concurrently."""
    (tmp_path / "001_first.sql").write_text("SELECT 'first'", encoding="utf-8")
    (tmp_path / "002_second.sql").write_text("SELECT 'second'", encoding="utf-8")
    lock = asyncio.Lock()
    events: list[str] = []
    first = PostgresDatabase(
        cast(Any, _MigrationPool(_MigrationConnection("first", lock, events))),
        cast(Any, object()),
    )
    second = PostgresDatabase(
        cast(Any, _MigrationPool(_MigrationConnection("second", lock, events))),
        cast(Any, object()),
    )

    await asyncio.gather(
        first.apply_migrations(tmp_path),
        second.apply_migrations(tmp_path),
    )

    assert events.count("first:locked") + events.count("second:locked") == 2
    assert events.count("first:unlocked") + events.count("second:unlocked") == 2
