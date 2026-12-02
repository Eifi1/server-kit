"""The legal change's ``sql`` extra (0.34): ``legal_change_mails`` as a mixin and the store over it,
on SQLite in memory with foreign keys on. Kurvenschmiede's table to the column — Alembic's
comparison of its model with the kit's finds nothing to change, server defaults compared too
(0.34.1: ``sent_at`` has none)."""

from __future__ import annotations

import importlib
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import DateTime, ForeignKey, MetaData, String, Table, event, inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

from eifi1_server_kit.auth.sql import AccountColumns, DemoAccountColumn
from eifi1_server_kit.legal.sql import LegalChangeMailColumns, SqlLegalChangeMails, _record
from eifi1_server_kit.legal.testing import check_legal_change_mail_store
from tests.legal._world import TERMS, Mailer, legal_for
from tests.sql_tables import person


class Base(DeclarativeBase):
    pass


class User(AccountColumns, DemoAccountColumn, Base):
    __tablename__ = "users"


class LegalChangeMail(LegalChangeMailColumns, Base):
    __tablename__ = "legal_change_mails"


class OtherBase(DeclarativeBase):
    pass


class Account(AccountColumns, OtherBase):
    """No demo column."""

    __tablename__ = "accounts"


class NoticeSent(LegalChangeMailColumns, OtherBase):
    __tablename__ = "notices_sent"
    __accounts_table__ = "accounts"


# ── Kurvenschmiede's model, as it is (domain/models/legal_change.py) ────────────────────────


class _KsBase(DeclarativeBase):
    pass


class _KsUser(AccountColumns, _KsBase):
    __tablename__ = "users"


class _KsLegalChangeMail(_KsBase):
    __tablename__ = "legal_change_mails"

    change_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _metadata(*models: type[Any]) -> MetaData:
    metadata = MetaData()
    for model in models:
        cast(Table, model.__table__).to_metadata(metadata)
    return metadata


def _ddl(model: type[Any]) -> str:
    table = cast(Table, model.__table__)
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    statements: list[Any] = [CreateTable(table), *(CreateIndex(index) for index in table.indexes)]
    return "\n".join(str(statement.compile(dialect=dialect)) for statement in statements)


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


async def _people(session: AsyncSession, model: type[Any]) -> tuple[list[int], list[int]]:
    """Two accounts the notice is owed to, and the three it is not where the model can say so."""
    owed = [(await person(session, model, f"owed{n}@example.org")).id for n in (1, 2)]
    gone = await person(session, model, "gone@example.org")
    gone.is_active = False
    leaving = await person(session, model, "leaving@example.org")
    leaving.deletion_requested_at = datetime(2026, 11, 30, tzinfo=UTC)
    not_owed = [gone.id, leaving.id]
    if hasattr(model, "is_demo"):
        demo = await person(session, model, "demo@example.org")
        demo.is_demo = True
        not_owed.append(demo.id)
    await session.commit()
    return owed, not_owed


# ── The table ───────────────────────────────────────────────────────────────


def test_the_module_names_its_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.legal.sql", raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(ImportError, match=r"install the kit with its sql extra, eifi1-server-kit\[sql\]"):
        importlib.import_module("eifi1_server_kit.legal.sql")


def test_the_table_is_kurvenschmiedes_to_the_column() -> None:
    kit = _ddl(LegalChangeMail).replace(",", "")
    assert sorted(kit.splitlines()) == sorted(_ddl(_KsLegalChangeMail).replace(",", "").splitlines())
    ddl = _ddl(LegalChangeMail)
    assert "change_key VARCHAR(40) NOT NULL" in ddl
    # No DEFAULT (0.34.1): Kurvenschmiede decides every default in its model (its migration 0025).
    assert "sent_at TIMESTAMP WITH TIME ZONE NOT NULL" in ddl
    assert "PRIMARY KEY (change_key, user_id)" in ddl
    assert "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE" in ddl
    assert "CREATE INDEX ix_legal_change_mails_user_id ON legal_change_mails (user_id)" in ddl


def test_alembic_finds_nothing_to_change_between_kurvenschmiede_s_model_and_the_kit_s() -> None:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    _metadata(_KsUser, _KsLegalChangeMail).create_all(engine)
    with engine.connect() as connection:
        # Kurvenschmiede's env.py compares server defaults, and so does this.
        context = MigrationContext.configure(connection, opts={"compare_type": True, "compare_server_default": True})
        assert compare_metadata(context, _metadata(_KsUser, LegalChangeMail)) == []
    engine.dispose()


def test_a_renamed_account_table_moves_the_foreign_key() -> None:
    assert "FOREIGN KEY(user_id) REFERENCES accounts (id) ON DELETE CASCADE" in _ddl(NoticeSent)


def test_the_record_s_insert_on_both_databases_and_no_other() -> None:
    values = {"change_key": "terms:2027-01-05", "user_id": 1, "sent_at": datetime(2026, 12, 1, tzinfo=UTC)}
    sql = str(_record(LegalChangeMail, values, "postgresql").compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
    assert "ON CONFLICT DO NOTHING" in sql
    with pytest.raises(NotImplementedError, match="PostgreSQL and SQLite, not mysql"):
        _record(LegalChangeMail, values, "mysql")


# ── The store ───────────────────────────────────────────────────────────────


async def test_the_store_keeps_the_contract(session: AsyncSession) -> None:
    owed, not_owed = await _people(session, User)
    await check_legal_change_mail_store(
        SqlLegalChangeMails(session, LegalChangeMail, accounts=User), owed=owed, not_owed=not_owed
    )


async def test_the_renamed_tables_without_a_demo_keep_it_too(session: AsyncSession) -> None:
    owed, not_owed = await _people(session, Account)
    await check_legal_change_mail_store(
        SqlLegalChangeMails(session, NoticeSent, accounts=Account), owed=owed, not_owed=not_owed
    )


async def test_each_record_is_committed_as_it_goes(engine: AsyncEngine, session: AsyncSession) -> None:
    """The send's rule: a run that dies half-way keeps what it sent. Another session sees each row."""
    owed, _ = await _people(session, User)
    store = SqlLegalChangeMails(session, LegalChangeMail, accounts=User)
    result = await legal_for(Mailer(), record=(TERMS,)).send(store, TERMS.key)
    assert (result.sent, result.mailed, result.recipients) == (2, 2, 2)
    async with async_sessionmaker(engine)() as other:
        rows = (await other.execute(select(LegalChangeMail.user_id, LegalChangeMail.sent_at))).all()
    assert sorted(user_id for user_id, _ in rows) == owed
    assert all(sent_at.tzinfo is not None for _, sent_at in rows)


async def test_the_store_writes_sent_at_itself_on_a_table_with_no_database_default(
    engine: AsyncEngine, session: AsyncSession
) -> None:
    """0.34.1: the database has no default for ``sent_at``, so the store's record and an ORM
    insert naming none are what write it — the moment of the record, in UTC."""
    async with engine.connect() as connection:
        columns = await connection.run_sync(lambda sync: inspect(sync).get_columns("legal_change_mails"))
    assert {column["name"]: column["default"] for column in columns}["sent_at"] is None
    owed, _ = await _people(session, User)
    before = datetime.now(UTC)
    await SqlLegalChangeMails(session, LegalChangeMail, accounts=User).record_sent(TERMS.key, owed[0])
    session.add(LegalChangeMail(change_key="privacy:2027-01-05", user_id=owed[1]))
    await session.commit()
    stamps = (await session.scalars(select(LegalChangeMail.sent_at).order_by(LegalChangeMail.user_id))).all()
    assert len(stamps) == 2 and all(before <= stamp <= datetime.now(UTC) for stamp in stamps)


async def test_the_rows_go_with_the_account(session: AsyncSession) -> None:
    owed, _ = await _people(session, User)
    store = SqlLegalChangeMails(session, LegalChangeMail, accounts=User)
    await store.record_sent(TERMS.key, owed[0])
    await session.delete(await session.get(User, owed[0]))
    await session.commit()
    assert await store.sent_ids(TERMS.key) == set()


class _BareBase(DeclarativeBase):
    pass


class _BareAccount(_BareBase):
    """An app's own account model with only what the recipients read: no demo, no deletion."""

    __tablename__ = "bare_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    locale: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool]


async def test_an_account_model_without_the_optional_columns_is_read_by_what_it_has(session: AsyncSession) -> None:
    store = SqlLegalChangeMails(session, LegalChangeMail, accounts=_BareAccount)
    assert len(store.owed()) == 2
    assert len(SqlLegalChangeMails(session, LegalChangeMail, accounts=User).owed()) == 4
