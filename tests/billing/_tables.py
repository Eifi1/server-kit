"""Billing's tables as two apps declare them, on ``tests/sql_tables.py``'s two bases, and the
ports' contract suites over the ``sql`` extra's stores: shared by the SQLite tests and the
opt-in PostgreSQL run (``tests/billing/test_layer2_sql_on_postgresql.py``). ``tests/conftest.py``
imports this module, so the PostgreSQL schema has these tables too.

* The kit's names (``users`` as payers): ``subscriptions`` and ``billing_events`` —
  keksdose's and Kurvenschmiede's.
* kastlan's shape (a company pays, the buyer stored): ``billing_subscriptions`` with its own
  ``company_id``, and ``provider_events``; and a person payer on a renamed account table,
  ``person_plans`` → ``accounts``.
"""

from __future__ import annotations

import secrets

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from eifi1_server_kit.billing.sql import (
    BillingEventColumns,
    BuyerColumn,
    SqlBillingEventStore,
    SqlBillingNoticeStore,
    SqlSubscriptionStore,
    SubscriptionColumns,
    UserPayerColumn,
)
from eifi1_server_kit.billing.testing import check_billing_event_store, check_notice_store, check_subscription_store
from tests.sql_tables import Account, Base, OtherBase, User, person


class Subscription(SubscriptionColumns, UserPayerColumn, Base):
    __tablename__ = "subscriptions"


class BillingEvent(BillingEventColumns, Base):
    __tablename__ = "billing_events"


class Company(OtherBase):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)


class CompanySubscription(SubscriptionColumns, BuyerColumn, OtherBase):
    """kastlan's: the company pays, one row each, the buyer beside it."""

    __tablename__ = "billing_subscriptions"

    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )


class ProviderEvent(BillingEventColumns, OtherBase):
    __tablename__ = "provider_events"


class PersonPlan(UserPayerColumn, SubscriptionColumns, OtherBase):
    """A person payer whose account table is ``accounts``."""

    __accounts_table__ = "accounts"
    __tablename__ = "person_plans"


async def _company(session: AsyncSession) -> int:
    company = Company(name=f"Company {secrets.token_hex(4)}")
    session.add(company)
    await session.flush()
    return company.id


async def _person(session: AsyncSession, model: type[User] | type[Account]) -> int:
    found = await person(session, model, f"{secrets.token_hex(6)}@example.com")
    return found.id


async def run_billing_suites(session: AsyncSession, *, renamed: bool = False) -> None:
    """Every billing store's contract suite on one schema: the kit's names, or kastlan's shape
    and a renamed account table (``renamed``)."""
    if renamed:
        companies = [await _company(session) for _ in range(4)]
        rows = SqlSubscriptionStore(session, CompanySubscription, payer="company_id")
        await check_subscription_store(rows, payer_id=companies[0], other_payer_id=companies[1])
        await check_billing_event_store(SqlBillingEventStore(session, ProviderEvent))
        notices = SqlBillingNoticeStore(session, CompanySubscription)
        await check_notice_store(notices, rows, payer_id=companies[2], other_payer_id=companies[3])
        people = SqlSubscriptionStore(session, PersonPlan)
        await check_subscription_store(people, payer_id=await _person(session, Account), other_payer_id=0)
        await session.commit()
        return
    users = [await _person(session, User) for _ in range(4)]
    store = SqlSubscriptionStore(session, Subscription)
    await check_subscription_store(store, payer_id=users[0], other_payer_id=users[1])
    await check_billing_event_store(SqlBillingEventStore(session, BillingEvent))
    await check_notice_store(
        SqlBillingNoticeStore(session, Subscription), store, payer_id=users[2], other_payer_id=users[3]
    )
