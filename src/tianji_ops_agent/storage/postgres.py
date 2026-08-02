"""Psycopg connection-pool and transaction helpers."""

from __future__ import annotations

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


class PostgresDatabase:
    """Own an async pool configured for both repositories and LangGraph."""

    def __init__(self, pool: DictConnectionPool) -> None:
        self.pool = pool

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
            kwargs={"autocommit": True, "row_factory": dict_row},
            min_size=min_size,
            max_size=max_size,
            open=False,
        )
        return cls(pool)

    async def open(self) -> None:
        await self.pool.open(wait=True)

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[DictConnection]:
        async with self.pool.connection() as connection:
            yield connection

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[DictConnection]:
        async with self.connection() as connection, connection.transaction():
            yield connection

    async def apply_migrations(self, migrations_directory: Path) -> None:
        migration_paths = sorted(migrations_directory.glob("*.sql"))
        if not migration_paths:
            raise ValueError("no PostgreSQL migrations were found")
        for migration_path in migration_paths:
            sql = migration_path.read_text(encoding="utf-8")
            async with self.transaction() as connection:
                await connection.execute(sql, prepare=False)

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
