"""Psycopg connection-pool and transaction helpers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

type DictConnection = AsyncConnection[DictRow]
type DictConnectionPool = AsyncConnectionPool[DictConnection]
type QueryParameters = Sequence[object] | Mapping[str, object] | None

_MIGRATION_LOCK_KEY = "tianji-ops-agent:postgres-migrations:v1"
# Windows + SelectorEventLoop: psycopg's fd-readiness wait rarely fires, so the
# connect handshake only completes when the timeout drives the poll loop. Without
# a bounded connect_timeout the pool worker hangs forever; on other platforms the
# timeout is just an upper bound and connects complete in milliseconds.
_CONNECT_TIMEOUT_SECONDS = 10


class PostgresDatabase:
    """Own an async pool configured for both repositories and LangGraph."""

    def __init__(
        self,
        pool: DictConnectionPool,
        resume_lock_pool: DictConnectionPool,
    ) -> None:
        self.pool = pool
        self.resume_lock_pool = resume_lock_pool

    @classmethod
    def from_dsn(
        cls,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
    ) -> PostgresDatabase:
        if min_size < 0:
            raise ValueError("minimum PostgreSQL pool size cannot be negative")
        if max_size < 1 or max_size < min_size:
            raise ValueError("maximum PostgreSQL pool size must be positive and at least min_size")
        pool: DictConnectionPool = AsyncConnectionPool(
            conninfo=dsn,
            connection_class=AsyncConnection,
            kwargs={
                "autocommit": True,
                "row_factory": dict_row,
                "connect_timeout": _CONNECT_TIMEOUT_SECONDS,
            },
            min_size=min_size,
            max_size=max_size,
            open=False,
        )
        resume_lock_pool: DictConnectionPool = AsyncConnectionPool(
            conninfo=dsn,
            connection_class=AsyncConnection,
            kwargs={
                "autocommit": True,
                "row_factory": dict_row,
                "connect_timeout": _CONNECT_TIMEOUT_SECONDS,
            },
            min_size=min_size,
            max_size=max_size,
            open=False,
        )
        return cls(pool, resume_lock_pool)

    async def open(self) -> None:
        await self.pool.open(wait=True)
        try:
            await self.resume_lock_pool.open(wait=True)
        except BaseException:
            await self.pool.close()
            raise

    async def close(self) -> None:
        await self.resume_lock_pool.close()
        await self.pool.close()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[DictConnection]:
        async with self.pool.connection() as connection:
            yield connection

    @asynccontextmanager
    async def resume_lock_connection(self) -> AsyncIterator[DictConnection]:
        """Check out a bounded connection reserved for advisory resume locks."""
        async with self.resume_lock_pool.connection() as connection:
            yield connection

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[DictConnection]:
        async with self.connection() as connection, connection.transaction():
            yield connection

    @asynccontextmanager
    async def migration_lock(self) -> AsyncIterator[DictConnection]:
        """Serialize application and checkpointer DDL across all control-plane starters."""
        async with self.connection() as connection:
            await connection.execute(
                "SELECT pg_advisory_lock(hashtextextended(%s, 0))",
                (_MIGRATION_LOCK_KEY,),
            )
            try:
                yield connection
            finally:
                await asyncio.shield(
                    connection.execute(
                        "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                        (_MIGRATION_LOCK_KEY,),
                    )
                )

    async def apply_migrations(self, migrations_directory: Path) -> None:
        migration_paths = sorted(migrations_directory.glob("*.sql"))
        if not migration_paths:
            raise ValueError("no PostgreSQL migrations were found")
        async with self.migration_lock() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tianji_schema_migrations (
                        name text PRIMARY KEY,
                        applied_at timestamptz NOT NULL DEFAULT now()
                    )
                    """,
                    prepare=False,
                )
            for migration_path in migration_paths:
                applied = await connection.execute(
                    "SELECT 1 FROM tianji_schema_migrations WHERE name = %s",
                    (migration_path.name,),
                )
                if await applied.fetchone() is not None:
                    continue
                migration_sql = migration_path.read_text(encoding="utf-8")
                async with connection.transaction():
                    await connection.execute(migration_sql, prepare=False)
                    await connection.execute(
                        "INSERT INTO tianji_schema_migrations (name) VALUES (%s)",
                        (migration_path.name,),
                    )

    async def execute(self, query: str, params: QueryParameters = None) -> None:
        async with self.connection() as connection:
            await connection.execute(query, params)

    async def fetch_all(self, query: str, params: QueryParameters = None) -> list[DictRow]:
        async with self.connection() as connection:
            cursor = await connection.execute(query, params)
            return await cursor.fetchall()

    async def fetch_column(self, query: str, params: QueryParameters = None) -> list[Any]:
        rows = await self.fetch_all(query, params)
        return [next(iter(row.values())) for row in rows]
