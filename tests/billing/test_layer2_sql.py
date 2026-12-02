"""Billing's ``sql`` extra on SQLite in memory: the column mixins against keksdose's and
Kurvenschmiede's own models (Alembic's comparison), the stores' contract suites on both test
schemas, and the webhook over the stores in one transaction.

No ``from __future__ import annotations``: FastAPI reads the webhook's dependencies below.
"""

import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, cast

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import Depends, FastAPI
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, MetaData, String, Table, UniqueConstraint, create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

from eifi1_server_kit.app_routes import mount
from eifi1_server_kit.billing import BillingProvider
from eifi1_server_kit.billing.ports import BillingPayer
from eifi1_server_kit.billing.router import BillingDeps, billing_webhook_router
from eifi1_server_kit.billing.sql import (
    BillingEventColumns,
    SqlBillingEventStore,
    SqlSubscriptionStore,
    SubscriptionColumns,
    UserPayerColumn,
)
from eifi1_server_kit.billing.testing import FakeBillingProvider, paddle_event, sign_paddle
from eifi1_server_kit.errors import install_contract_error_handlers
from tests.billing._layer2 import NOW, PLANS, SECRET, settings
from tests.billing._tables import (
    BillingEvent,
    CompanySubscription,
    PersonPlan,
    ProviderEvent,
    Subscription,
    run_billing_suites,
)
from tests.sql_tables import Base, OtherBase, User, person

# ── the mixins against the apps' own models ───────────────────────────────────


class _Ids(DeclarativeBase):
    pass


class _KitUser(_Ids):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)


class _KitSubscription(SubscriptionColumns, UserPayerColumn, _Ids):
    __tablename__ = "subscriptions"


class _KitEvent(BillingEventColumns, _Ids):
    __tablename__ = "billing_events"


def _app_models(word: int) -> MetaData:
    """keksdose's ``models/subscription.py`` as it is (``word`` 20), or Kurvenschmiede's
    ``models/billing.py`` (``word`` 16): the row with its ``TimestampMixin``, and the events."""

    class AppBase(DeclarativeBase):
        pass

    class AppUser(AppBase):
        __tablename__ = "users"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)

    class AppSubscription(AppBase):
        __tablename__ = "subscriptions"
        id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(
            ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
        )
        plan_code: Mapped[str] = mapped_column(String(32), nullable=False)
        status: Mapped[str] = mapped_column(String(word), nullable=False)
        source: Mapped[str] = mapped_column(String(word), nullable=False)
        trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        comped_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
        provider: Mapped[str | None] = mapped_column(String(word), nullable=True)
        provider_customer_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
        provider_subscription_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
        provider_price_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
        updated_from_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        billing_notice_sent: Mapped[str | None] = mapped_column(String(64), nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
        updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    class AppEvent(AppBase):
        __tablename__ = "billing_events"
        __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_billing_events_provider_event"),)
        id: Mapped[int] = mapped_column(primary_key=True)
        provider: Mapped[str] = mapped_column(String(word), nullable=False)
        event_id: Mapped[str] = mapped_column(String(200), nullable=False)
        type: Mapped[str] = mapped_column(String(100), nullable=False)
        occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
        received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
        processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    return AppBase.metadata


def _differences(app: MetaData) -> list[Any]:
    engine = create_engine("sqlite://")
    app.create_all(engine)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        found: list[Any] = compare_metadata(context, _Ids.metadata)
    engine.dispose()
    return found


def test_alembic_finds_nothing_to_change_between_keksdose_s_models_and_the_kit_s() -> None:
    assert _differences(_app_models(20)) == []


def test_kurvenschmiede_widens_its_three_words_and_nothing_else() -> None:
    """Kurvenschmiede's ``status``, ``source`` and ``provider`` are ``String(16)``: one migration
    widens them to the kit's 20 (an ``ALTER COLUMN … TYPE VARCHAR(20)``, no rewrite)."""
    changes = [change for diff in _differences(_app_models(16)) for change in diff]
    assert sorted((change[0], change[2], change[3]) for change in changes) == [
        ("modify_type", "billing_events", "provider"),
        ("modify_type", "subscriptions", "provider"),
        ("modify_type", "subscriptions", "source"),
        ("modify_type", "subscriptions", "status"),
    ]


def _ddl(model: type[Any]) -> str:
    table = cast(Table, model.__table__)
    indexes = sorted(table.indexes, key=lambda index: str(index.name))
    statements: list[Any] = [CreateTable(table), *(CreateIndex(index) for index in indexes)]
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return "\n".join(str(statement.compile(dialect=dialect)) for statement in statements)


def test_the_tables_take_their_names_from_the_app() -> None:
    rows, events = _ddl(Subscription), _ddl(BillingEvent)
    assert "status VARCHAR(20) NOT NULL" in rows and "CHECK" not in rows
    assert "trial_ends_at TIMESTAMP WITH TIME ZONE" in rows
    assert "cancel_at_period_end BOOLEAN NOT NULL" in rows
    assert "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE" in rows
    assert "CREATE UNIQUE INDEX ix_subscriptions_user_id ON subscriptions (user_id)" in rows
    assert "CREATE INDEX ix_subscriptions_provider_subscription_id" in rows
    assert "CONSTRAINT uq_billing_events_provider_event UNIQUE (provider, event_id)" in events
    assert "CONSTRAINT uq_provider_events_provider_event UNIQUE (provider, event_id)" in _ddl(ProviderEvent)
    assert "FOREIGN KEY(user_id) REFERENCES accounts (id) ON DELETE CASCADE" in _ddl(PersonPlan)
    company = _ddl(CompanySubscription)
    assert "provider_payer_user_id INTEGER," in company and "user_id INTEGER NOT NULL" not in company


# ── the stores ───────────────────────────────────────────────────────────────


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(OtherBase.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session


async def test_every_billing_store_keeps_its_ports_promises_on_both_schemas(session: AsyncSession) -> None:
    await run_billing_suites(session)
    await run_billing_suites(session, renamed=True)


async def test_the_webhook_records_and_applies_over_the_stores_in_one_transaction(engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as setup:
        payer = await person(setup, User, "ada@example.com")
        setup.add(Subscription(user_id=payer.id, plan_code="pro", status="trialing", source="trial"))
        await setup.commit()

    async def session() -> AsyncIterator[AsyncSession]:
        async with sessions() as found:
            yield found

    async def rows(found: Annotated[AsyncSession, Depends(session)]) -> SqlSubscriptionStore[Subscription]:
        return SqlSubscriptionStore(found, Subscription)

    async def events(found: Annotated[AsyncSession, Depends(session)]) -> SqlBillingEventStore[BillingEvent]:
        return SqlBillingEventStore(found, BillingEvent)

    async def nobody() -> BillingPayer:
        raise AssertionError("the webhook asks for no payer")

    deps = BillingDeps(
        settings=settings,
        viewer=nobody,
        payer=nobody,
        subscriptions=rows,
        events=events,
        client=FakeBillingProvider,
        catalogue=PLANS,
        now=lambda: NOW,
    )
    app = FastAPI()
    mount(app, billing_webhook_router(deps), prefix="/api/v1")
    install_contract_error_handlers(app)

    async def post(price_id: str, event_id: str) -> int:
        event = paddle_event("checkout", payer_ref=f"user:{payer.id}", price_id=price_id, app="garden", at=NOW)
        event["event_id"] = event_id
        raw = json.dumps(event).encode()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return (
                await client.post("/api/v1/webhooks/paddle", content=raw, headers=sign_paddle(raw, SECRET))
            ).status_code

    assert await post("pri_unknown", "evt_retried") == 503
    assert await post("pri_team_chf_year", "evt_applied") == 200
    assert await post("pri_team_chf_year", "evt_applied") == 200
    async with sessions() as check:
        row = await SqlSubscriptionStore(check, Subscription).row_of(payer.id)
        assert row is not None and (row.status, row.plan_code, row.provider) == ("active", "team", "paddle")
        recorded = SqlBillingEventStore(check, BillingEvent)
        assert await recorded.seen(BillingProvider.PADDLE, "evt_applied")
        assert not await recorded.seen(BillingProvider.PADDLE, "evt_retried")
