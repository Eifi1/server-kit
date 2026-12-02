"""Billing's layer 2 ports: who a request bills, the subscription rows, the events, the notice
job's rows, and the app's hooks (``docs/billing-harmonization.md`` §3–§6, §12, §14 and §16 in
``Eifi1/ui-kit``).

Layer 1 (:mod:`eifi1_server_kit.billing`) decides; layer 2 reads and writes the app's rows
through these ports and answers the routes. The three apps wrote the same service three
times — keksdose's and Kurvenschmiede's ``billing_service.py``, kastlan's ``BillingService`` —
over one row each and different table names (``subscriptions``, kastlan's
``billing_subscriptions``). Here the row is a protocol, so an app keeps its table and its
names: :mod:`eifi1_server_kit.billing.sql` is the ready store over the kit's column mixins,
:mod:`eifi1_server_kit.billing.testing` the in-memory one.

* :class:`BillingPayer` — who a request bills (§2.5, §12.1): the payer the row belongs to
  (keksdose's and Kurvenschmiede's user, kastlan's company) and the person acting (the
  viewer, the buyer of a checkout).
* :class:`SubscriptionStore` — the payer's row, a webhook's row, a new row and a write.
* :class:`BillingEventStore` — layer 1's :class:`~eifi1_server_kit.billing.EventStore` and
  the webhook's one transaction.
* :class:`BillingNoticeStore` — the notice job's rows, the claim and the marker (§14.7).
* :class:`BillingHooks` — what only the app knows: usage, its currency, the buyer's name,
  and the trail of an operator's plan change.
* :class:`PlanTarget` — whose plan an operator changes (§6, §14.12).

No FastAPI and no SQLAlchemy here: a CLI or a job runs the service without either.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from eifi1_server_kit.billing.plans import BillingCurrency
from eifi1_server_kit.billing.standing import SubscriptionRow, SubscriptionSource, SubscriptionStatus
from eifi1_server_kit.billing.webhooks import EventStore

if TYPE_CHECKING:
    from eifi1_server_kit.billing.service import PlanGrant

__all__ = [
    "BillingEventStore",
    "BillingHooks",
    "BillingNoticeStore",
    "BillingPayer",
    "NewSubscription",
    "NoticePayer",
    "NoticeRow",
    "PlanTarget",
    "SubscriptionStore",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingPayer:
    """Who a billing request is for (§2.5, §12.1), as the app's dependency answers it.

    * ``payer_id`` — the payer the subscription row belongs to: keksdose's and
      Kurvenschmiede's user, kastlan's acting company. The checkout's payer reference is
      built from it (``"user:42"``, ``"company:7"``).
    * ``user_id`` — the person acting: the viewer of the overview (kastlan compares it with
      the stored buyer, §16.2), the buyer of a checkout (``buyer`` in its custom data where
      the app records one).
    * ``email`` — the person's sign-in address: a checkout without a provider customer on
      the row finds or creates the ONE customer that address is across the apps (§15.2.11).
    * ``locale`` — the person's language as the app stores it (``de-CH``); a hosted checkout
      opens in it (:func:`~eifi1_server_kit.billing.paddle_locale`). ``None`` sends none.
    * ``manages_billing`` — kastlan's company admin: only they are told who bought the
      subscription (the status's ``standing``, §16.3). A person-payer app leaves it true.
    * ``account`` — the app's own object (its user, its company), for its hooks.
    """

    payer_id: int
    user_id: int
    email: str | None = None
    locale: str | None = None
    manages_billing: bool = True
    account: Any = None


@dataclass(frozen=True, slots=True, kw_only=True)
class NewSubscription:
    """A row the service creates: an operator's grant for a payer without one (§6). Every
    payer has a row from its creation on (§12.12), so this is the repair of a fault, written
    as the grant itself — the app's own ``new_row`` (the trial, the beta) stays the app's."""

    payer_id: int
    plan_code: str
    status: SubscriptionStatus
    source: SubscriptionSource
    comped_until: datetime | None = None


class SubscriptionStore[RowT: SubscriptionRow](Protocol):
    """The app's subscription table (§3.2): one row per payer. Every method runs on the
    request's session; a write flushes and none commits."""

    async def row_of(self, payer_id: int) -> RowT | None:
        """The payer's row, or ``None``. Read it past row-level security where the table has
        it (§12.33): a missing row reads as good standing."""
        ...

    async def row_by_subscription(self, subscription_id: str) -> RowT | None:
        """The row linked to the provider's subscription id — a webhook's fallback when its
        event carries no payer reference this app reads (§5). Never by the customer id
        (§15.2.11)."""
        ...

    async def add(self, new: NewSubscription) -> RowT:
        """Insert a row for ``new.payer_id`` and flush."""
        ...

    async def write(self, row: RowT, changes: Mapping[str, object]) -> None:
        """Set ``changes`` — column name to value — on ``row`` and flush. An enum is
        written as its value; a column the row does not have is a :class:`ValueError`."""
        ...


class BillingEventStore(EventStore, Protocol):
    """Layer 1's :class:`~eifi1_server_kit.billing.EventStore` (``billing_events``, §5) and
    the webhook's ONE transaction: the route commits the recorded event and the applied row
    together, or rolls both back for the provider's retry. On the session the webhook's
    :class:`SubscriptionStore` writes on — kastlan's system session, past tenant RLS
    (§12.20)."""

    async def commit(self) -> None:
        """Commit the transaction."""
        ...

    async def rollback(self) -> None:
        """Roll the transaction back."""
        ...


class NoticeRow(SubscriptionRow, Protocol):
    """A row the notice job reads (§14.7): layer 1's
    :class:`~eifi1_server_kit.billing.SubscriptionRow` and its marker, the last notice's
    :attr:`~eifi1_server_kit.billing.BillingNotice.key`."""

    @property
    def billing_notice_sent(self) -> str | None:
        """The last notice's key, ``None`` before the first."""
        ...


class NoticePayer[PayerT](NamedTuple):
    """Whom the app mails for a row (§14.7), and whether the account is skipped: a
    deactivated account and one with a deletion request are sent nothing (kastlan's company
    without an active admin counts as deactivated)."""

    payer: PayerT
    deactivated: bool = False
    deletion_requested: bool = False


class BillingNoticeStore[RowT: NoticeRow](Protocol):
    """The notice job's rows (§14.7), on a session that reads every payer's — the job's
    trusted one."""

    async def rows(self) -> Sequence[RowT]:
        """The rows a notice can be owed on — status in
        :data:`~eifi1_server_kit.billing.NOTICE_STATUSES` — in a stable order."""
        ...

    async def claim(self, row: RowT, key: str) -> bool:
        """Take ``row`` for this run before its mail goes: ``False`` when another run holds
        it or has stored ``key`` already. The marker alone keeps a run AFTER a run from
        sending twice, not a run BESIDE one (Cloud Scheduler's retry while the first still
        sends): Kurvenschmiede's ``SELECT … FOR UPDATE SKIP LOCKED``, the lock held to the
        next :meth:`commit`."""
        ...

    async def mark_sent(self, row: RowT, key: str) -> None:
        """Store ``key`` as the row's ``billing_notice_sent``."""
        ...

    async def commit(self) -> None:
        """Commit: per row, so a run that dies halfway keeps the markers of what it sent."""
        ...


async def _no_usage(payer_id: int) -> Mapping[str, int]:
    return {}


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingHooks:
    """What only the app knows, answered per request by its ``hooks`` dependency (so each
    hook may close over the request's session).

    * ``usage`` — what the payer (by ``payer_id``) has, per dimension (§12.15): the
      overview's ``usage``, a plan switch's ``over_limit``, an operator's plan change's
      figures. Default: nothing.
    * ``currency`` — the payer's currency before a subscription names one (§4, §12.18):
      the account's stored currency, else its locale's (Kurvenschmiede: CHF for ``de-CH``,
      EUR otherwise). Default: none, so the service's ``default_currency`` (CHF).
    * ``buyer_name`` — the stored buyer's display name for another admin's caption (§16.3):
      ``(payer_id, buyer_user_id)`` → the name while the buyer is still an active member of
      the payer, else ``None``. Only asked where the row stores a buyer (kastlan).
    * ``plan_changed`` — the trail of an operator's plan change (§6): ``(admin, target,
      grant)``, in the change's transaction. keksdose logs only a change that moved the row
      (:attr:`~eifi1_server_kit.billing.service.PlanGrant.changed`), Kurvenschmiede every
      one; :meth:`~eifi1_server_kit.billing.service.PlanGrant.detail` is the contract's
      ``detail``. Default: no trail.
    """

    usage: Callable[[int], Awaitable[Mapping[str, int]]] = _no_usage
    currency: Callable[[BillingPayer], BillingCurrency | str] | None = None
    buyer_name: Callable[[int, int], Awaitable[str | None]] | None = None
    plan_changed: Callable[[Any, PlanTarget, PlanGrant[Any]], Awaitable[None]] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanTarget:
    """Whose plan an operator changes (§6, §14.12), as the app's target dependency answers
    it after its own refusals (an unknown account 404, keksdose's demo 409,
    Kurvenschmiede's reviewer 404).

    * ``payer_id`` — the payer whose row the grant writes.
    * ``email`` — the target's address for the confirmation
      (:func:`~eifi1_server_kit.user_admin.require_confirmation`); ``None`` for a company,
      which ``acknowledged`` alone confirms.
    * ``answer`` — the app's own fields of the answer (keksdose's ``user_id``), for its
      ``plan_change_model``.
    * ``account`` — the app's own object, for its ``plan_changed`` hook.
    """

    payer_id: int
    email: str | None = None
    answer: Mapping[str, object] = field(default_factory=dict)
    account: Any = None
