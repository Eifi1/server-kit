"""Tour progress's ``sql`` extra: the table as a mixin and the store over it, on SQLite in memory
with foreign keys on. The mixin is Kurvenschmiede's and kastlan's ``tour_completions`` column for
column — Alembic's comparison of their models with the kit's finds nothing to change — so either
app adopts it with no migration."""

from __future__ import annotations

import importlib
import sys
from collections.abc import AsyncIterator, Collection, Mapping
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import DateTime, ForeignKey, MetaData, String, Table, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from eifi1_server_kit.auth.sql import AccountColumns
from eifi1_server_kit.tours import TourProgressPatch, TourProgressService
from eifi1_server_kit.tours.sql import SqlTourProgressStore, TourCompletionColumns, _upsert
from eifi1_server_kit.tours.testing import InMemoryTourProgressStore, check_tour_progress_store
from tests.sql_tables import person

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class User(AccountColumns, Base):
    __tablename__ = "users"


class TourCompletion(TourCompletionColumns, Base):
    __tablename__ = "tour_completions"


class OtherBase(DeclarativeBase):
    pass


class Account(AccountColumns, OtherBase):
    __tablename__ = "accounts"


class Walkthrough(TourCompletionColumns, OtherBase):
    __tablename__ = "walkthroughs"
    __accounts_table__ = "accounts"


# ── Kurvenschmiede's and kastlan's model, as it is (domain/models/tour.py in both) ──────────


class _AppBase(DeclarativeBase):
    pass


class _AppUser(AccountColumns, _AppBase):
    __tablename__ = "users"


class _AppTourCompletion(_AppBase):
    __tablename__ = "tour_completions"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tour_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def _metadata(*models: type[Any]) -> MetaData:
    metadata = MetaData()
    for model in models:
        cast(Table, model.__table__).to_metadata(metadata)
    return metadata


def _ddl(model: type[Any]) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(CreateTable(cast(Table, model.__table__)).compile(dialect=dialect))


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


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session


# ── The table ───────────────────────────────────────────────────────────────


def test_the_module_names_its_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.tours.sql", raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(ImportError, match=r"install the kit with its sql extra, eifi1-server-kit\[sql\]"):
        importlib.import_module("eifi1_server_kit.tours.sql")


def test_the_table_is_the_apps_to_the_column() -> None:
    assert sorted(_ddl(TourCompletion).replace(",", "").splitlines()) == sorted(
        _ddl(_AppTourCompletion).replace(",", "").splitlines()
    )
    ddl = _ddl(TourCompletion)
    assert "tour_id VARCHAR(64) NOT NULL" in ddl
    assert "completed_at TIMESTAMP WITH TIME ZONE" in ddl
    assert "PRIMARY KEY (user_id, tour_id)" in ddl
    assert "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE" in ddl


def test_alembic_finds_nothing_to_change_between_the_apps_model_and_the_kits() -> None:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    _metadata(_AppUser, _AppTourCompletion).create_all(engine)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, _metadata(User, TourCompletion)) == []
    engine.dispose()


def test_a_renamed_account_table_moves_the_foreign_key() -> None:
    assert "FOREIGN KEY(user_id) REFERENCES accounts (id) ON DELETE CASCADE" in _ddl(Walkthrough)


def test_an_unknown_dialect_is_refused() -> None:
    with pytest.raises(NotImplementedError, match="PostgreSQL and SQLite, not mysql"):
        _upsert(TourCompletion, [{"user_id": 1, "tour_id": "intro", "completed_at": None}], "mysql")


# ── The store ───────────────────────────────────────────────────────────────


async def test_the_sql_store_keeps_the_contract(session: AsyncSession) -> None:
    one, two = await person(session, User, "one@example.org"), await person(session, User, "two@example.org")
    await check_tour_progress_store(SqlTourProgressStore(session, TourCompletion), user_id=one.id, other_user_id=two.id)


async def test_the_renamed_table_keeps_the_contract_too(session: AsyncSession) -> None:
    one, two = await person(session, Account, "one@example.org"), await person(session, Account, "two@example.org")
    await check_tour_progress_store(SqlTourProgressStore(session, Walkthrough), user_id=one.id, other_user_id=two.id)


async def test_the_fake_keeps_the_contract() -> None:
    await check_tour_progress_store(InMemoryTourProgressStore(), user_id=1, other_user_id=2)


async def test_the_suite_needs_two_accounts() -> None:
    with pytest.raises(ValueError, match="two different accounts"):
        await check_tour_progress_store(InMemoryTourProgressStore(), user_id=1, other_user_id=1)


class _ForgetsNothing(InMemoryTourProgressStore):
    """A store whose delete does nothing: the suite names the promise it breaks."""

    async def write(self, user_id: int, upserts: Mapping[str, datetime | None], deletes: Collection[str]) -> None:
        await super().write(user_id, upserts, ())


async def test_the_suite_names_a_broken_promise() -> None:
    with pytest.raises(AssertionError, match="each delete removes its row"):
        await check_tour_progress_store(_ForgetsNothing(), user_id=1, other_user_id=2)


async def test_the_service_merges_on_the_tables(session: AsyncSession) -> None:
    """The kit's service over the SQL store: the later completion wins, a forget deletes, and the
    rows go with the account."""
    user = await person(session, User, "ada@example.org")
    service = TourProgressService(SqlTourProgressStore(session, TourCompletion), now=lambda: NOW)
    earlier = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    await service.update(user.id, TourProgressPatch.model_validate({"completed": {"intro": earlier, "old": ""}}))
    answer = await service.update(
        user.id, TourProgressPatch.model_validate({"completed": {"intro": NOW}, "forget": ["old"]})
    )
    assert answer.completed == {"intro": NOW}
    assert await service.export(user.id) == [{"tour_id": "intro", "completed_at": "2026-11-30T12:00:00Z"}]
    await session.delete(user)
    await session.flush()
    assert await SqlTourProgressStore(session, TourCompletion).completions(user.id) == {}


def test_postgresql_gets_the_same_upsert() -> None:
    statement = _upsert(TourCompletion, [{"user_id": 1, "tour_id": "intro", "completed_at": None}], "postgresql")
    sql = str(statement.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
    assert "ON CONFLICT (user_id, tour_id) DO UPDATE SET completed_at = excluded.completed_at" in sql
