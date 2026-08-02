"""Official LangGraph PostgreSQL checkpoint construction."""

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from tianji_ops_agent.storage.postgres import DictConnectionPool


def create_async_postgres_checkpointer(pool: DictConnectionPool) -> AsyncPostgresSaver:
    """Bind the official saver to the application-owned psycopg pool."""
    return AsyncPostgresSaver(pool)
