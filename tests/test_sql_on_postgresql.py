"""The ``sql`` extra's feedback and translation review stores, and round B's (0.34: tour progress,
the legal-change record, the notification switches, the demo's accounts), on a real PostgreSQL, opt-in.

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
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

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
