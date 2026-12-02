"""Billing's ``sql`` extra on a real PostgreSQL, opt-in, as ``tests/test_sql_on_postgresql.py``
runs the feedback's: the stores' contract suites on both schemas (``timestamptz``, the unique
event key's violation inside a transaction), and the notice job's claim, whose ``FOR UPDATE
SKIP LOCKED`` SQLite never runs. Without ``EIFI1_TEST_POSTGRES_URL`` these skip."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from eifi1_server_kit.billing.ports import NewSubscription
from eifi1_server_kit.billing.sql import SqlBillingNoticeStore, SqlSubscriptionStore
from eifi1_server_kit.billing.standing import SubscriptionSource, SubscriptionStatus
from tests.billing._tables import Subscription, run_billing_suites
from tests.sql_tables import User, person


@pytest.fixture
async def engine(postgres_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(postgres_database)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_every_billing_suite_passes_on_postgresql_on_both_schemas(engine: AsyncEngine) -> None:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await run_billing_suites(session)
        await run_billing_suites(session, renamed=True)


async def test_a_run_beside_a_run_skips_the_row_the_first_holds(engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as first, sessions() as second:
        payer = await person(first, User, "ada@example.com")
        row = await SqlSubscriptionStore(first, Subscription).add(
            NewSubscription(
                payer_id=payer.id, plan_code="pro", status=SubscriptionStatus.TRIALING, source=SubscriptionSource.TRIAL
            )
        )
        await first.commit()
        key = "trial_ending:2026-11-07T09:00Z"
        assert await SqlBillingNoticeStore(first, Subscription).claim(row, key)
        assert not await SqlBillingNoticeStore(second, Subscription).claim(row, key), "SKIP LOCKED"
        await first.commit()
        assert await SqlBillingNoticeStore(second, Subscription).claim(row, key), "released at the commit"
        await second.commit()
