"""Work owed after the commit (``eifi1_server_kit.database.owe``, ``owe_on_rollback``; keksdose's
``infrastructure/after_commit.py``, round A of the kit inventory A6).

keksdose's three copies of this queue had drifted: only one kept what a later SAVEPOINT's
rollback did not undo, and all three sent at a savepoint's RELEASE, before the outer transaction
had committed anything. Its cases are pinned here, with the ones the kit adds: owing before any
SQL, a commit that fails at the database, and a session closed with its transaction open.

On SQLite in memory through aiosqlite, as the kit's other ``sql`` tests.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from eifi1_server_kit.database import Database, DatabaseSettings, owe, owe_on_rollback

sent: list[tuple[str, list[str]]] = []


@pytest.fixture(autouse=True)
def _clear_sent() -> None:
    sent.clear()


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite://")
    yield engine
    await engine.dispose()


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session inside a transaction, as every caller owes after its own writes."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await session.connection()
        yield session


@asynccontextmanager
async def _database() -> AsyncIterator[Database]:
    database = Database(DatabaseSettings(database_url="sqlite+aiosqlite://"), hide_parameters=True)
    try:
        yield database
    finally:
        await database.dispose()


async def _first(items: list[str]) -> None:
    sent.append(("first", items))


async def _second(items: list[str]) -> None:
    sent.append(("second", items))


async def _broken(items: list[str]) -> None:
    raise RuntimeError("down")


# --- owe -------------------------------------------------------------------------------------


async def test_each_sender_gets_its_items_as_one_list_once_the_transaction_commits(db: AsyncSession) -> None:
    owe(db, _first, "a")
    owe(db, _second, "x")
    owe(db, _first, "b", "c")
    owe(db, _first)  # nothing to owe
    assert sent == []

    await db.commit()
    assert sent == [("first", ["a", "b", "c"]), ("second", ["x"])]

    await db.commit()  # the next transaction owes nothing
    assert len(sent) == 2


async def test_a_rollback_sends_nothing(db: AsyncSession) -> None:
    owe(db, _first, "a")
    await db.rollback()
    await db.commit()
    assert sent == []


async def test_a_savepoint_that_rolls_back_takes_only_what_was_owed_inside_it(db: AsyncSession) -> None:
    owe(db, _first, "before")
    async with db.begin_nested():
        owe(db, _first, "in a released savepoint")
    failed = await db.begin_nested()
    owe(db, _first, "in the failed savepoint")
    deeper = await db.begin_nested()
    owe(db, _first, "in a savepoint within it")
    await deeper.commit()
    await failed.rollback()
    owe(db, _first, "after")

    await db.commit()
    assert sent == [("first", ["before", "in a released savepoint", "after"])]


async def test_a_savepoints_release_sends_nothing_before_the_outer_commit(db: AsyncSession) -> None:
    owe(db, _first, "a")
    async with db.begin_nested():
        pass
    assert sent == []  # the outer transaction can still roll back
    await db.rollback()
    await db.commit()
    assert sent == []


async def test_owed_before_any_sql_a_rollback_still_drops_it(engine: AsyncEngine) -> None:
    """Without the transaction it begins, the items would wait for the NEXT commit."""
    async with async_sessionmaker(engine)() as session:
        owe(session, _first, "a")
        await session.rollback()
        await session.commit()
    assert sent == []


async def test_a_commit_that_fails_and_a_session_closed_open_send_nothing(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with async_sessionmaker(engine)() as session:
        await session.connection()
        owe(session, _first, "closed with the transaction open")
    assert sent == []

    async def refuse(self: AsyncSession) -> None:
        await self.connection()
        raise RuntimeError("the database went away at the commit")

    async with _database() as database:
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            with pytest.raises(RuntimeError, match="went away"):
                async with database.unit_of_work() as session:
                    owe(session, _first, "a commit that failed")
    assert sent == []


async def test_the_unit_of_work_sends_from_its_commit() -> None:
    async with _database() as database:
        async with database.unit_of_work() as session:
            owe(session, _first, "a")
            assert sent == []
        assert sent == [("first", ["a"])]

        with pytest.raises(RuntimeError):
            async with database.unit_of_work() as session:
                owe(session, _first, "b")
                raise RuntimeError("halfway")
    assert sent == [("first", ["a"])]


async def test_a_sender_that_raises_is_logged_and_costs_the_others_and_the_commit_nothing(
    db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    owe(db, _broken, "a")
    owe(db, _second, "x")
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.database"):
        await db.commit()
    assert sent == [("second", ["x"])]
    assert "_broken failed" in caplog.text


async def test_one_session_holds_one_set_of_listeners_however_much_it_owes(db: AsyncSession) -> None:
    for item in ("a", "b", "c"):
        owe(db, _first, item)
    await db.commit()
    assert sent == [("first", ["a", "b", "c"])]


# --- owe_on_rollback -------------------------------------------------------------------------


async def test_work_owed_on_rollback_is_forgiven_by_the_commit(db: AsyncSession) -> None:
    owe_on_rollback(db, _first, "a")
    async with db.begin_nested():
        owe_on_rollback(db, _first, "in a released savepoint")
    await db.commit()
    assert sent == []


async def test_work_owed_on_rollback_runs_when_the_transaction_ends_without_a_commit(db: AsyncSession) -> None:
    owe_on_rollback(db, _first, "a", "b")
    owe_on_rollback(db, _second, "x")
    owe_on_rollback(db, _first)  # nothing to owe
    await db.rollback()
    assert sent == [("first", ["a", "b"]), ("second", ["x"])]
    await db.rollback()
    assert len(sent) == 2


async def test_a_savepoint_that_rolls_back_runs_only_what_was_owed_inside_it(db: AsyncSession) -> None:
    owe_on_rollback(db, _first, "before")
    failed = await db.begin_nested()
    owe_on_rollback(db, _first, "in the failed savepoint")
    await failed.rollback()
    assert sent == [("first", ["in the failed savepoint"])]

    await db.commit()
    assert sent == [("first", ["in the failed savepoint"])]


async def test_a_session_closed_open_runs_what_it_owed_on_rollback(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.database"):
        async with async_sessionmaker(engine)() as session:
            owe_on_rollback(session, _first, "a file saved for a row that never committed")
            owe_on_rollback(session, _broken, "b")
    assert sent == [("first", ["a file saved for a row that never committed"])]
    assert "_broken failed" in caplog.text  # logged, never raised into the close
