"""Billing's tables as SQLAlchemy declarative mixins, and the stores over them — the ``sql``
extra (``docs/billing-harmonization.md`` §3.2, §5 and §14.7 in ``Eifi1/ui-kit``).

**The table names are the app's**: keksdose and Kurvenschmiede call the row ``subscriptions``,
kastlan ``billing_subscriptions``; all three keep ``billing_events``. So these are COLUMN
mixins, as :mod:`eifi1_server_kit.teams.sql`'s are: the app subclasses each on its own base,
names the table and writes its own migration.

* :class:`SubscriptionColumns` — the row (§3.2), keksdose's column for column: ``plan_code``
  ``String(32)``; ``status``, ``source`` and ``provider`` ``String(20)`` (the vocabulary's
  words, no ``CHECK``, so a new word is no migration); the dates as ``timestamptz``
  (:class:`~eifi1_server_kit.auth.sql.UtcDateTime`); ``cancel_at_period_end`` ``NOT NULL``;
  the provider's ids ``String(200)``, the customer and the subscription indexed;
  ``billing_notice_sent`` ``String(64)`` (§14.7); ``created_at`` and ``updated_at``.
* :class:`UserPayerColumn` — the payer is a person (keksdose, Kurvenschmiede): ``user_id``,
  a ``CASCADE`` foreign key to the accounts, unique and indexed (one row per payer). A payer
  that is something else (kastlan's company) declares its own column and names it to the
  store.
* :class:`BuyerColumn` — ``provider_payer_user_id`` (§15.2.11, kastlan): the admin who bought,
  no foreign key (the buyer may leave, the row stays).
* :class:`BillingEventColumns` — the event store (§5): ``provider``, ``event_id``, ``type``,
  ``occurred_at``, ``received_at``, ``processed_at``, unique per ``(provider, event_id)`` as
  ``uq_<table>_provider_event`` (keksdose's and Kurvenschmiede's
  ``uq_billing_events_provider_event``).

**The stores**, on the request's ``AsyncSession``, every write flushing and none committing
but the two whose port asks for it:

* :class:`SqlSubscriptionStore` — :class:`~eifi1_server_kit.billing.ports.SubscriptionStore`,
  the payer's column named (``payer="user_id"``, kastlan's ``"company_id"``);
* :class:`SqlBillingEventStore` — :class:`~eifi1_server_kit.billing.ports.BillingEventStore`:
  a raced duplicate's unique violation rolls the session back and is
  :class:`~eifi1_server_kit.billing.DuplicateEventError` (a savepoint is what SQLite's driver
  can't nest; nothing before ``record`` needs keeping, ``seen`` only reads); ``commit`` and
  ``rollback`` are the webhook's one transaction;
* :class:`SqlBillingNoticeStore` — :class:`~eifi1_server_kit.billing.ports.BillingNoticeStore`:
  the claim is ``SELECT … FOR UPDATE SKIP LOCKED`` (PostgreSQL; SQLite has no row locks and
  takes the statement without).

**What differs per app** (the README's adoption notes): Kurvenschmiede's ``status``,
``source`` and ``provider`` are ``String(16)`` — one migration widens them; kastlan's dates
are naive ``DateTime``, its status and source enum types, its ids ``String(100)`` and its
constraints named otherwise — a migration, or its own model under the stores, which read the
row through the protocol and write whatever the model maps.

Needs the ``sql`` extra (``eifi1-server-kit[sql]``).
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast

try:
    from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint, select, update
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapped, declared_attr, mapped_column
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.billing.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

from eifi1_server_kit.auth.sql import UtcDateTime, _assign, _new, _PointsAtAccounts
from eifi1_server_kit.billing.events import NormalisedEvent
from eifi1_server_kit.billing.notices import NOTICE_STATUSES
from eifi1_server_kit.billing.ports import NewSubscription
from eifi1_server_kit.billing.settings import BillingProvider
from eifi1_server_kit.billing.webhooks import DuplicateEventError
from eifi1_server_kit.clock import utc_now

__all__ = [
    "BillingEventColumns",
    "BuyerColumn",
    "SqlBillingEventStore",
    "SqlBillingNoticeStore",
    "SqlSubscriptionStore",
    "SubscriptionColumns",
    "UserPayerColumn",
]

#: A vocabulary word's width: ``status``, ``source``, ``provider`` (keksdose's, kastlan's provider).
_WORD = 20
#: A provider id's width: ``ctm_…``, ``sub_…``, ``pri_…``, ``evt_…``.
_ID = 200


class SubscriptionColumns:
    """The payer's subscription row (§3.2): what layer 1's
    :class:`~eifi1_server_kit.billing.SubscriptionRow` reads, the notice job's marker and the
    row's own times. The payer's column is a mixin of its own (:class:`UserPayerColumn`)."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: A catalogue code, lowercase (§3.1).
    plan_code: Mapped[str] = mapped_column(String(32), nullable=False)
    #: :class:`~eifi1_server_kit.billing.SubscriptionStatus`'s word.
    status: Mapped[str] = mapped_column(String(_WORD), nullable=False)
    #: :class:`~eifi1_server_kit.billing.SubscriptionSource`'s word.
    source: Mapped[str] = mapped_column(String(_WORD), nullable=False)
    trial_ends_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    #: A free grant's end; ``NULL`` is no end — or, on a ``beta`` row, the launch plus 12
    #: months (:func:`~eifi1_server_kit.billing.effective_comped_until`).
    comped_until: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str | None] = mapped_column(String(_WORD), nullable=True)
    provider_customer_id: Mapped[str | None] = mapped_column(String(_ID), index=True, nullable=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(_ID), index=True, nullable=True)
    #: The price the subscription pays now (§15.2.10), from every snapshot.
    provider_price_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    #: The provider event that last wrote the row: the ordering guard (§5).
    updated_from_event_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    #: The last trial or grant end notice mailed (:attr:`~eifi1_server_kit.billing.BillingNotice.key`).
    billing_notice_sent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utc_now, onupdate=utc_now, nullable=False)


class UserPayerColumn(_PointsAtAccounts):
    """The payer is a person (§2.5, decision 5): ``user_id``, one row each, gone with the
    account (``CASCADE``, §12.23). The accounts' table is ``__accounts_table__`` (``users``)."""

    @declared_attr
    def user_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey(cls._account_id(), ondelete="CASCADE"), unique=True, index=True, nullable=False)


class BuyerColumn:
    """The admin who bought (§15.2.11, kastlan's): the one person the portal opens for. No
    foreign key: the buyer may leave the payer or be erased, and the row stays."""

    provider_payer_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class BillingEventColumns:
    """One provider event, recorded and applied in one transaction (§5). Holds no buyer data:
    the type, the times and the provider's id, never the body."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(_WORD), nullable=False)
    event_id: Mapped[str] = mapped_column(String(_ID), nullable=False)
    #: The provider's own name for it (``subscription.updated``), for the log.
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    #: Empty until the event was decided; an event for no payer stays empty, and findable.
    processed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    @classmethod
    def table_args(cls) -> tuple[Any, ...]:
        """The unique ``(provider, event_id)``, named ``uq_<table>_provider_event``: a
        delivery seen twice is applied once."""
        table = cast(Any, cls).__tablename__
        return (UniqueConstraint("provider", "event_id", name=f"uq_{table}_provider_event"),)

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Any, ...]:
        return cls.table_args()


def _written(value: object) -> object:
    """A value as the row's string columns store it: an enum's value."""
    return value.value if isinstance(value, enum.Enum) else value


class SqlSubscriptionStore[RowT: SubscriptionColumns]:
    """:class:`~eifi1_server_kit.billing.ports.SubscriptionStore` over the app's subscription
    model, whose payer column is ``payer`` (``"user_id"``; kastlan's ``"company_id"``)."""

    def __init__(self, session: AsyncSession, model: type[RowT], *, payer: str = "user_id") -> None:
        self._session = session
        self._model = model
        self._payer = payer

    def _column(self, name: str) -> Any:
        return getattr(self._model, name)

    async def row_of(self, payer_id: int) -> RowT | None:
        rows = await self._session.scalars(select(self._model).where(self._column(self._payer) == payer_id))
        return rows.one_or_none()

    async def row_by_subscription(self, subscription_id: str) -> RowT | None:
        found = select(self._model).where(self._column("provider_subscription_id") == subscription_id).limit(1)
        return (await self._session.scalars(found)).one_or_none()

    async def add(self, new: NewSubscription) -> RowT:
        row = _new(
            self._model,
            {
                self._payer: new.payer_id,
                "plan_code": new.plan_code,
                "status": _written(new.status),
                "source": _written(new.source),
                "comped_until": new.comped_until,
                "cancel_at_period_end": False,
            },
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def write(self, row: RowT, changes: Mapping[str, object]) -> None:
        _assign(row, {name: _written(value) for name, value in changes.items()})
        await self._session.flush()


class SqlBillingEventStore[EventT: BillingEventColumns]:
    """:class:`~eifi1_server_kit.billing.ports.BillingEventStore` over the app's event model
    (:class:`BillingEventColumns`), on the webhook's session."""

    def __init__(self, session: AsyncSession, model: type[EventT]) -> None:
        self._session = session
        self._model = model

    def _match(self, provider: BillingProvider | str, event_id: str) -> Any:
        model: Any = self._model
        return (model.provider == str(provider)) & (model.event_id == event_id)

    async def seen(self, provider: BillingProvider, event_id: str) -> bool:
        model: Any = self._model
        found = await self._session.scalar(select(model.id).where(self._match(provider, event_id)).limit(1))
        return found is not None

    async def record(self, event: NormalisedEvent, *, received_at: datetime) -> None:
        self._session.add(
            _new(
                self._model,
                {
                    "provider": str(event.provider),
                    "event_id": event.event_id,
                    "type": event.provider_type,
                    "occurred_at": event.occurred_at,
                    "received_at": received_at,
                },
            )
        )
        try:
            await self._session.flush()
        except IntegrityError:
            await self._session.rollback()
            raise DuplicateEventError(f"{event.provider} event {event.event_id} is recorded already") from None

    async def mark_processed(self, provider: BillingProvider, event_id: str, *, processed_at: datetime) -> None:
        await self._session.execute(
            update(self._model).where(self._match(provider, event_id)).values(processed_at=processed_at)
        )

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()


class SqlBillingNoticeStore[RowT: SubscriptionColumns]:
    """:class:`~eifi1_server_kit.billing.ports.BillingNoticeStore` over the app's subscription
    model, on the job's trusted session (every payer's rows)."""

    def __init__(self, session: AsyncSession, model: type[RowT]) -> None:
        self._session = session
        self._model = model

    async def rows(self) -> Sequence[RowT]:
        model: Any = self._model
        words = sorted(status.value for status in NOTICE_STATUSES)
        return list(await self._session.scalars(select(model).where(model.status.in_(words)).order_by(model.id)))

    async def claim(self, row: RowT, key: str) -> bool:
        model: Any = self._model
        held: Any = row
        claimed = (
            await self._session.execute(
                select(model.billing_notice_sent).where(model.id == held.id).with_for_update(skip_locked=True)
            )
        ).first()
        return claimed is not None and claimed.billing_notice_sent != key

    async def mark_sent(self, row: RowT, key: str) -> None:
        _assign(row, {"billing_notice_sent": key})
        await self._session.flush()

    async def commit(self) -> None:
        await self._session.commit()
