"""The ``sql`` extra's feedback and translation review stores, and round B's (0.34: tour progress,
the legal-change record, the notification switches, the demo's accounts), and the step owed before a
commit (``database.owe_before_commit``), on a real PostgreSQL, opt-in.

The kit's own runs use SQLite in memory, which takes the same statements but not the same
types: JSONB, ``timestamptz``, ``ON CONFLICT`` and ``LIKE … ESCAPE`` are PostgreSQL's in every
app. So the contract suites run here too, on both schemas of ``tests/sql_tables.py``, when
``EIFI1_TEST_POSTGRES_URL`` names a database whose role may create databases::

    EIFI1_TEST_POSTGRES_URL=postgresql+asyncpg://user:password@127.0.0.1:5432/maintenance \\
        uv run pytest tests/test_sql_on_postgresql.py

The database is the kit's own plugin's (``eifi1_server_kit.database.testing``, 0.33, loaded in
``tests/conftest.py``): this worker's ``eifi1_kit_<worker>_p<pid>``, both schemas built once,
every table emptied before each test, dropped at the end without ``WITH (FORCE)`` — which ended
an autovacuum worker's session too and failed when the role could not signal it. Without the
variable the tests skip (``EIFI1_REQUIRE_POSTGRES=1`` fails them): CI and a laptop without
PostgreSQL run the SQLite half only.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from eifi1_server_kit.database import owe, owe_before_commit
from tests.sql_tables import run_feedback_suites, run_round_b_suites, run_translation_review_suite


@pytest.fixture
async def engine(postgres_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(postgres_database)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_every_feedback_suite_passes_on_postgresql_on_both_schemas(engine: AsyncEngine, tmp_path: Path) -> None:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await run_feedback_suites(session, tmp_path / "objects")
        await run_feedback_suites(session, tmp_path / "objects", renamed=True)


async def test_the_translation_review_suite_passes_on_postgresql_on_both_schemas(engine: AsyncEngine) -> None:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await run_translation_review_suite(session)
        await run_translation_review_suite(session, renamed=True)


async def test_round_b_s_stores_pass_on_postgresql_on_both_schemas(engine: AsyncEngine) -> None:
    """Tour progress's upsert, the legal record's ``ON CONFLICT DO NOTHING`` and its ``FILTER``
    count, the switches and the demo's ``timestamptz`` cutoff, on the database the apps run (0.34)."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await run_round_b_suites(session)
        await run_round_b_suites(session, renamed=True)


purged: list[list[str]] = []


async def _purge(keys: list[str]) -> None:
    purged.append(keys)


async def _purge_unnamed(session: AsyncSession, keys: list[str]) -> None:
    named = set((await session.scalars(text("SELECT key FROM named WHERE key = ANY(:keys)"), {"keys": keys})).all())
    owe(session, _purge, *[key for key in keys if key not in named])


async def test_a_step_owed_before_the_commit_keeps_the_savepoint_rule_on_postgresql(engine: AsyncEngine) -> None:
    """``owe_before_commit`` (0.34) on PostgreSQL's own SAVEPOINTs, Kurvenschmiede's case: the key
    let go in a savepoint released inside one that rolled back is named again by the restored
    row, and its step never runs; the key let go for good is asked about at the outermost commit
    and purged after it."""
    purged.clear()
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await session.execute(text("CREATE TEMPORARY TABLE named (key text PRIMARY KEY) ON COMMIT DROP"))
        await session.execute(text("INSERT INTO named VALUES ('kept'), ('let-go')"))
        outer = await session.begin_nested()
        inner = await session.begin_nested()
        await session.execute(text("DELETE FROM named WHERE key = 'kept'"))
        owe_before_commit(session, _purge_unnamed, "kept")
        await inner.commit()
        await outer.rollback()
        await session.execute(text("DELETE FROM named WHERE key = 'let-go'"))
        owe_before_commit(session, _purge_unnamed, "let-go")
        assert (await session.scalars(text("SELECT key FROM named"))).all() == ["kept"]
        assert purged == []
        await session.commit()
    assert purged == [["let-go"]]
