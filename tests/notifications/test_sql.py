"""The notification switches' ``sql`` extra (0.34): the table as mixins per part and the store over
it, on SQLite in memory with foreign keys on. Kurvenschmiede's ``notification_preferences`` and
kastlan's ``notification_type_settings`` to the column — Alembic's comparison of their models
with the kit's finds nothing to change — and keksdose's three switches on a table named
otherwise."""

from __future__ import annotations

import importlib
import sys
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, cast

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Boolean, DateTime, ForeignKey, MetaData, String, Table, event, func
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from eifi1_server_kit.auth.sql import AccountColumns
from eifi1_server_kit.notifications import (
    NotificationType,
    NotificationTypes,
    StoredSwitches,
    TypeSwitchesPatch,
    unsubscribe_token,
)
from eifi1_server_kit.notifications.sql import (
    InAppSwitchColumn,
    NotificationSwitchColumns,
    PushSwitchColumn,
    SqlNotificationSwitchStore,
)
from eifi1_server_kit.notifications.switches import NotificationSwitches
from eifi1_server_kit.notifications.testing import check_notification_switch_store
from tests.sql_tables import person


class _Stamped:
    """The apps' own timestamp mixin, kept beside the kit's."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Base(DeclarativeBase):
    pass


class User(AccountColumns, Base):
    __tablename__ = "users"


class NotificationPreference(NotificationSwitchColumns, _Stamped, Base):
    """Kurvenschmiede: the e-mail switch alone."""

    __tablename__ = "notification_preferences"


class NotificationTypeSetting(NotificationSwitchColumns, InAppSwitchColumn, _Stamped, Base):
    """kastlan: in the app and by e-mail, its type column called ``type_id``."""

    __tablename__ = "notification_type_settings"
    __type_column__ = "type_id"


class OtherBase(DeclarativeBase):
    pass


class Account(AccountColumns, OtherBase):
    __tablename__ = "accounts"


class Switch(NotificationSwitchColumns, InAppSwitchColumn, PushSwitchColumn, OtherBase):
    """keksdose's three switches, on an account table named otherwise."""

    __tablename__ = "switches"
    __accounts_table__ = "accounts"


# ── Kurvenschmiede's and kastlan's models, as they are ───────────────────────────────────────


class _AppBase(DeclarativeBase):
    pass


class _AppUser(AccountColumns, _AppBase):
    __tablename__ = "users"


class _KsPreference(_Stamped, _AppBase):
    __tablename__ = "notification_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    notification_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class _KaSetting(_Stamped, _AppBase):
    __tablename__ = "notification_type_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    type_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    app: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    email: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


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


# ── The tables ──────────────────────────────────────────────────────────────


def test_the_module_names_its_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.notifications.sql", raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(ImportError, match=r"install the kit with its sql extra, eifi1-server-kit\[sql\]"):
        importlib.import_module("eifi1_server_kit.notifications.sql")


@pytest.mark.parametrize(
    ("kit", "app"), [(NotificationPreference, _KsPreference), (NotificationTypeSetting, _KaSetting)]
)
def test_the_tables_are_the_apps_to_the_column(kit: type[Any], app: type[Any]) -> None:
    assert sorted(_ddl(kit).replace(",", "").splitlines()) == sorted(_ddl(app).replace(",", "").splitlines())


def test_the_parts_and_the_names() -> None:
    ks, ka, kd = _ddl(NotificationPreference), _ddl(NotificationTypeSetting), _ddl(Switch)
    assert "PRIMARY KEY (user_id, notification_type)" in ks and "notification_type VARCHAR(40) NOT NULL" in ks
    assert "app BOOLEAN" not in ks and "push BOOLEAN" not in ks
    assert "PRIMARY KEY (user_id, type_id)" in ka and "app BOOLEAN" in ka and "push BOOLEAN" not in ka
    assert "FOREIGN KEY(user_id) REFERENCES accounts (id) ON DELETE CASCADE" in kd
    assert "push BOOLEAN" in kd and "app BOOLEAN" in kd and "email BOOLEAN" in kd


@pytest.mark.parametrize(
    ("kit", "app"), [(NotificationPreference, _KsPreference), (NotificationTypeSetting, _KaSetting)]
)
def test_alembic_finds_nothing_to_change_between_the_apps_models_and_the_kits(kit: type[Any], app: type[Any]) -> None:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    _metadata(_AppUser, app).create_all(engine)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, _metadata(_AppUser, kit)) == []
    engine.dispose()


# ── The store ───────────────────────────────────────────────────────────────


async def _two(session: AsyncSession, model: type[Any]) -> tuple[int, int]:
    one, two = await person(session, model, "one@example.org"), await person(session, model, "two@example.org")
    return one.id, two.id


@pytest.mark.parametrize(
    ("model", "channels"),
    [(NotificationPreference, ("email",)), (NotificationTypeSetting, ("app", "email"))],
)
async def test_each_app_s_store_keeps_the_contract(
    session: AsyncSession, model: type[Any], channels: tuple[str, ...]
) -> None:
    one, two = await _two(session, User)
    store = SqlNotificationSwitchStore(session, model, accounts=User)
    await check_notification_switch_store(store, user_id=one, other_user_id=two, missing_user_id=999, channels=channels)


async def test_keksdose_s_three_switches_keep_it_too(session: AsyncSession) -> None:
    one, two = await _two(session, Account)
    store = SqlNotificationSwitchStore(session, Switch, accounts=Account)
    await check_notification_switch_store(store, user_id=one, other_user_id=two, missing_user_id=999)


async def test_a_switch_the_table_lacks_is_refused_not_lost(session: AsyncSession) -> None:
    one, _ = await _two(session, User)
    store = SqlNotificationSwitchStore(session, NotificationPreference, accounts=User)
    with pytest.raises(ValueError, match="maps no app"):
        await store.write(one, {"feedback_answered": StoredSwitches(app=True, email=False)})


async def test_many_accounts_are_read_in_one_go(session: AsyncSession) -> None:
    one, two = await _two(session, User)
    store = SqlNotificationSwitchStore(session, NotificationTypeSetting, accounts=User)
    await store.write(one, {"a_type": StoredSwitches(app=True), "b_type": StoredSwitches(email=False)})
    await store.write(two, {"a_type": StoredSwitches(email=True)})
    assert await store.stored_for([one, two, 999]) == {
        one: {"a_type": StoredSwitches(app=True), "b_type": StoredSwitches(email=False)},
        two: {"a_type": StoredSwitches(email=True)},
    }
    assert await store.stored_for([]) == {}


async def test_the_switches_go_with_the_account(session: AsyncSession) -> None:
    one, _ = await _two(session, User)
    store = SqlNotificationSwitchStore(session, NotificationPreference, accounts=User)
    await store.write(one, {"a_type": StoredSwitches(email=False)})
    await session.delete(await session.get(User, one))
    await session.flush()
    assert await store.stored(one) == {}


async def test_the_unsubscribe_runs_on_the_tables(session: AsyncSession) -> None:
    """Kurvenschmiede's registry, its token, its table: the e-mail off, the answer the same."""
    one, _ = await _two(session, User)
    types = NotificationTypes(
        NotificationType("feedback_answered", app=None, email=True),
        NotificationType("share_granted", app=None, email=False),
        push_channel=False,
    )
    store = SqlNotificationSwitchStore(session, NotificationPreference, accounts=User)
    switches = NotificationSwitches(store, types)
    await switches.update(one, types, {"share_granted": TypeSwitchesPatch(email=True)})
    await switches.unsubscribe("secret", unsubscribe_token("secret", one, "share_granted"), every=True)
    assert await store.stored(one) == {
        "feedback_answered": StoredSwitches(email=False),
        "share_granted": StoredSwitches(email=False),
    }
