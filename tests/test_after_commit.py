"""Work owed after the commit (``eifi1_server_kit.database.owe``, ``owe_on_rollback``; keksdose's
``infrastructure/after_commit.py``, round A of the kit inventory A6), and the step owed before it
(``owe_before_commit``, 0.34, Kurvenschmiede's).

keksdose's three copies of this queue had drifted: only one kept what a later SAVEPOINT's
rollback did not undo, and all three sent at a savepoint's RELEASE, before the outer transaction
had committed anything. Its cases are pinned here, with the ones the kit adds: owing before any
SQL, a commit that fails at the database, and a session closed with its transaction open.
Kurvenschmiede's object store asked its before-commit question at a savepoint's release, and
deleted a file under a row the enclosing savepoint's rollback restored: that case is pinned too.

On SQLite in memory through aiosqlite, as the kit's other ``sql`` tests.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from eifi1_server_kit.database import Database, DatabaseSettings, owe, owe_before_commit, owe_on_rollback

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
async def _database() -> AsyncGenerator[Database]:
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


# --- owe_before_commit (0.34) ----------------------------------------------------------------


class _Base(DeclarativeBase):
    pass


class _Named(_Base):
    """The keys a row still names: Kurvenschmiede's feedback attachments, reduced to the key."""

    __tablename__ = "named"
    key: Mapped[str] = mapped_column(primary_key=True)


@pytest.fixture
async def named(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session over the ``named`` table, holding ``kept`` and ``let-go``, committed; no
    autoflush, so only the kit's flush puts a pending row where a step can see it."""
    async with engine.begin() as connection:
        await connection.run_sync(_Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False, autoflush=False)() as session:
        session.add_all([_Named(key="kept"), _Named(key="let-go")])
        await session.commit()
        sent.clear()
        yield session


async def _purge_unnamed(session: AsyncSession, keys: list[str]) -> None:
    """Kurvenschmiede's question, last thing before the commit: which of the keys let go does no
    row name any more? Those it owes to the purge, which waits for the commit."""
    sent.append(("asked", keys))
    named = set((await session.scalars(select(_Named.key).where(_Named.key.in_(keys)))).all())
    owe(session, _first, *[key for key in keys if key not in named])


async def _step(session: AsyncSession, items: list[str]) -> None:
    sent.append(("step", items))


refusals = {"left": 0}


async def _refusing(session: AsyncSession, items: list[str]) -> None:
    if refusals["left"]:
        refusals["left"] -= 1
        raise LookupError("not now")
    sent.append(("refusing", items))


async def _owes_a_second_round(session: AsyncSession, items: list[str]) -> None:
    sent.append(("first round", items))
    owe_before_commit(session, _step, *items)


async def _forever(session: AsyncSession, items: list[str]) -> None:
    owe_before_commit(session, _forever, *items)


async def test_a_step_runs_at_the_outermost_commit_after_its_last_flush_and_owes_the_rest(
    named: AsyncSession,
) -> None:
    named.add(_Named(key="filed-again"))  # pending: only the kit's flush lets the step see it
    await named.execute(delete(_Named).where(_Named.key == "let-go"))
    owe_before_commit(named, _purge_unnamed, "let-go", "filed-again")
    owe_before_commit(named, _step, "x")
    owe_before_commit(named, _purge_unnamed, "kept")
    owe_before_commit(named, _step)  # nothing to owe
    assert sent == []

    await named.commit()
    assert sent == [("asked", ["let-go", "filed-again", "kept"]), ("step", ["x"]), ("first", ["let-go"])]
    await named.commit()  # the next transaction owes no step: its listeners find nothing to run
    assert len(sent) == 3


async def test_a_savepoint_s_release_runs_no_step(named: AsyncSession) -> None:
    """The release fires ``before_commit`` too, while the transaction can still name the key
    again: the step waits for the outermost commit, and the key named again stays."""
    async with named.begin_nested():
        await named.execute(delete(_Named).where(_Named.key == "let-go"))
        owe_before_commit(named, _purge_unnamed, "let-go")
    assert sent == []
    named.add(_Named(key="let-go"))
    await named.commit()
    assert sent == [("asked", ["let-go"])]


async def test_a_step_owed_in_a_savepoint_released_inside_one_that_rolled_back_never_runs(named: AsyncSession) -> None:
    """Kurvenschmiede's bug (its 0.33 adoption): asked at the inner savepoint's release, the key
    was unnamed, and the file went after the commit — under the row the outer savepoint's
    rollback restored. Here the step goes with the outer savepoint, and what was owed before
    and after it still runs."""
    owe_before_commit(named, _step, "before")
    outer = await named.begin_nested()
    inner = await named.begin_nested()
    await named.execute(delete(_Named).where(_Named.key == "kept"))
    owe_before_commit(named, _purge_unnamed, "kept")
    await inner.commit()
    assert sent == []
    await outer.rollback()
    owe_before_commit(named, _step, "after")

    await named.commit()
    assert sent == [("step", ["before", "after"])]
    assert (await named.scalars(select(_Named.key).order_by(_Named.key))).all() == ["kept", "let-go"]


async def test_a_rollback_a_failed_commit_and_a_close_run_no_step(
    engine: AsyncEngine, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    owe_before_commit(db, _step, "rolled back")
    await db.rollback()
    await db.commit()

    async with async_sessionmaker(engine)() as session:
        owe_before_commit(session, _step, "closed with the transaction open")

    async def refuse(self: AsyncSession) -> None:
        await self.connection()
        raise RuntimeError("the database went away at the commit")

    async with _database() as database:
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            with pytest.raises(RuntimeError, match="went away"):
                async with database.unit_of_work() as session:
                    owe_before_commit(session, _step, "a commit that failed")
    assert sent == []


async def test_the_unit_of_work_runs_the_steps_at_its_commit() -> None:
    async with _database() as database:
        async with database.unit_of_work() as session:
            owe_before_commit(session, _step, "a")
            assert sent == []
        assert sent == [("step", ["a"])]


async def test_a_step_that_raises_fails_the_commit_and_stays_owed_with_those_after_it(db: AsyncSession) -> None:
    """Part of the write, unlike a sender: the commit fails. The step that raised and the ones
    after it are still owed, so the commit tried again runs them — and not the ones that ran."""
    refusals["left"] = 1
    owe_before_commit(db, _step, "ran")
    owe_before_commit(db, _refusing, "refused once")
    owe_before_commit(db, _owes_a_second_round, "after it")
    with pytest.raises(LookupError, match="not now"):
        await db.commit()
    assert sent == [("step", ["ran"])]

    await db.commit()
    assert sent == [
        ("step", ["ran"]),
        ("refusing", ["refused once"]),
        ("first round", ["after it"]),
        ("step", ["after it"]),  # owed by a step: the next round
    ]


async def test_a_failed_step_and_a_rollback_run_nothing_more(db: AsyncSession) -> None:
    refusals["left"] = 1
    owe_before_commit(db, _refusing, "refused")
    with pytest.raises(LookupError):
        await db.commit()
    await db.rollback()
    await db.commit()
    assert sent == []


async def test_steps_that_keep_owing_steps_fail_the_commit(db: AsyncSession) -> None:
    owe_before_commit(db, _forever, "again")
    with pytest.raises(RuntimeError, match=r"kept owing more steps \(100 rounds\): tests\.test_after_commit\._forever"):
        await db.commit()
    await db.rollback()


async def test_the_outermost_transaction_committed_over_an_open_savepoint_says_its_steps_never_ran(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """``begin_nested()`` left open inside ``session.begin()``: SQLAlchemy fires ``before_commit``
    only while the savepoint is innermost, which a release looks the same as. The steps cannot
    run then, and dropping them in silence would hide it."""
    async with async_sessionmaker(engine)() as session:
        transaction = await session.begin()
        await session.begin_nested()
        owe_before_commit(session, _step, "a")
        with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.database"):
            await transaction.commit()
    assert sent == []
    assert "never ran: tests.test_after_commit._step" in caplog.text

    async with async_sessionmaker(engine)() as session:
        await session.begin_nested()
        owe_before_commit(session, _step, "b")
        await session.commit()  # the session's commit releases the savepoint first
    assert sent == [("step", ["b"])]
