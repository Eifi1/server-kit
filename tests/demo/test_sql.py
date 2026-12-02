"""The demo's accounts over the account table (0.34): count, reap and mint on SQLite in memory with
foreign keys on — keksdose's, Kurvenschmiede's and kastlan's three queries as one."""

from __future__ import annotations

import importlib
import logging
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, delete, event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

from eifi1_server_kit.auth.sql import AccountColumns, DemoAccountColumn
from eifi1_server_kit.demo import DEMO_FIRST_NAME, DemoGate, DemoSettings, is_demo_address
from eifi1_server_kit.demo.sql import SqlDemoAccounts
from tests.auth_fakes import PlainHasher

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
CUTOFF = NOW - timedelta(hours=24)


class Base(DeclarativeBase):
    pass


class User(AccountColumns, DemoAccountColumn, Base):
    __tablename__ = "users"


class Note(Base):
    """A row of a demo account's, gone with it by the database's rule."""

    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))


class Membership(Base):
    """What a fresh demo account joins (Kurvenschmiede's demo team)."""

    __tablename__ = "memberships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))


class Bare(Base):
    """An app's own account model, with no ``last_login_at``."""

    __tablename__ = "bare_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    locale: Mapped[str] = mapped_column(String(16))
    role: Mapped[str] = mapped_column(String(16))
    is_demo: Mapped[bool] = mapped_column(Boolean)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    company: Mapped[str] = mapped_column(String(40), default="")


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys_on(connection: Any, record: Any) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session


async def ready(session: AsyncSession) -> bool:
    return True


def accounts(session: AsyncSession, **options: Any) -> SqlDemoAccounts[User]:
    values: dict[str, Any] = {"domain": "kurvenschmiede.app", "hasher": PlainHasher(), "role": "MEMBER", "ready": ready}
    values.update(options)
    return SqlDemoAccounts(session, User, **values)


async def _demo(session: AsyncSession, hours_ago: float, *, demo: bool = True) -> User:
    made = NOW - timedelta(hours=hours_ago)
    user = User(
        email=f"u{hours_ago}-{demo}@example.org",
        password_hash="x",
        first_name="Demo",
        last_name="",
        locale="en",
        role="MEMBER",
        is_demo=demo,
        created_at=made,
    )
    session.add(user)
    await session.flush()
    session.add(Note(user_id=user.id))
    await session.flush()
    return user


def test_the_module_names_its_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.demo.sql", raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(ImportError, match=r"install the kit with its sql extra, eifi1-server-kit\[sql\]"):
        importlib.import_module("eifi1_server_kit.demo.sql")


async def test_only_live_demo_accounts_are_counted(session: AsyncSession) -> None:
    await _demo(session, 1)
    await _demo(session, 24)  # exactly at the cutoff: live
    await _demo(session, 30)
    await _demo(session, 1, demo=False)
    assert await accounts(session).count_live(cutoff=CUTOFF) == 2


async def test_the_reap_takes_the_oldest_stale_ones_and_commits(
    engine: AsyncEngine, session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    oldest, older, old = await _demo(session, 50), await _demo(session, 40), await _demo(session, 30)
    live, person = await _demo(session, 2), await _demo(session, 50, demo=False)
    await session.commit()
    with caplog.at_level(logging.INFO, logger="eifi1_server_kit.demo"):
        assert await accounts(session).reap(cutoff=CUTOFF, limit=2) == 2
    assert "2 stale demo account(s) deleted" in caplog.text and "@" not in caplog.text
    async with async_sessionmaker(engine)() as other:
        left = set(await other.scalars(select(User.id)))
        notes = set(await other.scalars(select(Note.user_id)))
    assert left == {old.id, live.id, person.id} and oldest.id not in notes and older.id not in notes


async def test_one_account_that_cannot_go_holds_back_no_other(
    session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    stuck, stale = await _demo(session, 50), await _demo(session, 40)

    async def delete_or_fail(session: AsyncSession, user: User) -> None:
        if user.id == stuck.id:
            raise RuntimeError("a row the app forgot blocks it")
        await session.delete(user)

    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.demo"):
        assert await accounts(session, delete=delete_or_fail).reap(cutoff=CUTOFF, limit=20) == 1
    assert "1 stale demo account(s) could not be deleted" in caplog.text
    assert await session.get(User, stuck.id) is not None
    assert (await session.scalars(select(User.id).where(User.id == stale.id))).first() is None


async def test_an_account_gone_meanwhile_is_no_failure(session: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    first, second = await _demo(session, 50), await _demo(session, 40)
    session.expunge_all()

    async def delete_both(session: AsyncSession, user: User) -> None:
        await session.execute(delete(User).where(User.id.in_([first.id, second.id])))

    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.demo"):
        assert await accounts(session, delete=delete_both).reap(cutoff=CUTOFF, limit=20) == 1
    assert caplog.text == ""


async def test_nothing_stale_reaps_and_commits_nothing(session: AsyncSession) -> None:
    await _demo(session, 1)
    assert await accounts(session).reap(cutoff=CUTOFF, limit=20) == 0
    assert session.in_transaction(), "no commit: nothing went"


async def test_a_fresh_demo_account_is_section_5_1_s(session: AsyncSession) -> None:
    joined: list[int] = []

    async def join(session: AsyncSession, user: User) -> None:
        session.add(Membership(user_id=user.id))
        joined.append(user.id)

    user = await accounts(session, prepare=join).mint(created_at=NOW, locale="fr")
    assert is_demo_address(user.email, "kurvenschmiede.app")
    assert (user.first_name, user.last_name, user.locale, user.role) == (DEMO_FIRST_NAME, "", "fr", "MEMBER")
    assert user.is_demo and user.email_verified_at == NOW and user.created_at == NOW and user.last_login_at == NOW
    assert user.password_hash.startswith("hashed:") and len(user.password_hash) > 40
    assert joined == [user.id]
    assert await session.scalar(select(Membership.user_id)) == user.id


async def test_a_model_without_a_last_sign_in_and_the_app_s_own_columns(session: AsyncSession) -> None:
    store = SqlDemoAccounts(
        session,
        Bare,
        domain="keksdose.app",
        hasher=PlainHasher(),
        role="MEMBER",
        ready=ready,
        extra={"company": "demo"},
    )
    user = await store.mint(created_at=NOW, locale="de-CH")
    assert user.company == "demo" and is_demo_address(user.email, "keksdose.app")


async def test_the_gate_runs_on_the_store(session: AsyncSession) -> None:
    """The start's checks on the tables: reap, count, readiness, then the mint at the gate's instant."""
    await _demo(session, 30)
    store = accounts(session)
    gate = DemoGate(DemoSettings(demo_session_enabled=True))
    admission = await gate.admit(
        "198.51.100.1", reap=store.reap, count_live=store.count_live, is_ready=store.is_ready, now=NOW
    )
    assert admission.reaped == 1
    user = await store.mint(created_at=admission.now, locale="en")
    assert await store.count_live(cutoff=admission.cutoff) == 1 and user.created_at == NOW
