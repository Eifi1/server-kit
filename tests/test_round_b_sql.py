"""Round B's SQL stores (0.34) on both schemas of ``tests/sql_tables.py``, on SQLite in memory: the
same suites ``tests/test_sql_on_postgresql.py`` runs on PostgreSQL, so both hold the same models to
the same checks."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from tests.sql_tables import Base, OtherBase, run_round_b_suites


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys_on(connection: Any, record: Any) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(OtherBase.metadata.create_all)
    yield engine
    await engine.dispose()


async def test_round_b_s_stores_pass_on_both_schemas_twice(engine: AsyncEngine) -> None:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        for _ in range(2):
            await run_round_b_suites(session)
            await run_round_b_suites(session, renamed=True)
