"""Billing layer 2's flows over the ports: the payer's routes, the webhook, an operator's plan
change and the notice job (``docs/billing-harmonization.md`` §4–§6, §12, §14.7, §15.2 and §16
in ``Eifi1/ui-kit``).

:class:`BillingService` is what keksdose's and Kurvenschmiede's ``billing_service`` and
kastlan's ``BillingService`` each did by hand around layer 1, with their refusals in one
order — the same order in every app now, and the one its routes
(:mod:`eifi1_server_kit.billing.router`) answer:

* **checkout** — 422 ``billing_plan_not_sold``, 503 for a payer without a row, 409
  ``billing_already_subscribed``, 503 ``billing_not_configured`` for a missing price id,
  then the provider (502 / 503);
* **plan switch and its preview** — 503 without a row, 409 ``billing_not_subscribed``, 422
  ``billing_plan_not_sold``, 409 ``billing_plan_unchanged``, 503, then the provider;
* **portal** — 503 without a row, 403 ``billing_portal_buyer_only`` (only where the row
  stores a buyer), 409 ``billing_not_at_provider``, then the provider;
* **cancel and resume** (kastlan's, opt-in) — 503 without a row, 409
  ``billing_not_at_provider``, then the provider.

**A payer without a row is the deployment's fault** (kastlan's rule, §12.12): every payer
gets one where it is created, so the service answers 503 ``billing_not_configured`` rather
than a free pass. Whoever is no payer (Kurvenschmiede's reviewer, a demo) is the app's
``payer`` dependency's to refuse, before the service is asked.

**The switch is the routes'**: the service never asks ``billing_enabled`` but in
:meth:`BillingService.status`, :meth:`BillingService.standing` and the notice job, so an
operator's plan change and a CLI work with billing off, as they did.

No FastAPI and no SQLAlchemy here.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

from eifi1_server_kit.billing.errors import BillingError, BillingErrorCode
from eifi1_server_kit.billing.events import NormalisedEvent, checkout_custom_data
from eifi1_server_kit.billing.notices import NoticeCandidate, OwedNotice, billing_notice_due
from eifi1_server_kit.billing.notices import billing_notices_owed as _billing_notices_owed
from eifi1_server_kit.billing.plans import BillingCurrency, PlanSpec, normalize_plan
from eifi1_server_kit.billing.ports import (
    BillingHooks,
    BillingNoticeStore,
    BillingPayer,
    NewSubscription,
    NoticePayer,
    NoticeRow,
    SubscriptionStore,
)
from eifi1_server_kit.billing.provider import (
    BillingProviderClient,
    cancel_at_period_end,
    require_new_checkout,
    require_plan_switch,
    require_portal_access,
    resume_scheduled_cancel,
    sold_plan,
    switch_price,
)
from eifi1_server_kit.billing.schemas import (
    BillingOverview,
    BillingStanding,
    BillingStatus,
    CheckoutAnswer,
    CheckoutRequest,
    PayerPlanOut,
    PlanOut,
    PlanSwitchPreview,
    PlanSwitchRequest,
    PortalRequest,
    ProviderSwitchPreview,
    plan_switch_preview,
    plans_out,
)
from eifi1_server_kit.billing.settings import BillingSettings
from eifi1_server_kit.billing.standing import SubscriptionRow, SubscriptionSource, SubscriptionStatus, grant_holds
from eifi1_server_kit.billing.webhooks import DispatchOutcome, EventStore, dispatch
from eifi1_server_kit.clock import Clock, utc_now

__all__ = [
    "BUYER_PREFIX",
    "BillingService",
    "NoticeRun",
    "PlanGrant",
    "PlanState",
    "billing_writes",
    "send_billing_notices",
]

logger = logging.getLogger("eifi1_server_kit.billing")

#: The prefix of the buyer reference a checkout carries where the app records the buyer
#: (§15.2.11, kastlan): ``"user:<id>"``, stored as the row's ``provider_payer_user_id``.
BUYER_PREFIX = "user"


def _ref(prefix: str, ident: int) -> str:
    return f"{prefix}:{ident}"


def _ident(prefix: str, ref: str | None) -> int | None:
    """The id in ``"<prefix>:<id>"``, or ``None`` for anything else — a digit string only,
    so ``"user:²"`` or ``"user: 7"`` is no reference."""
    if ref is None or not ref.startswith(f"{prefix}:"):
        return None
    digits = ref[len(prefix) + 1 :]
    return int(digits) if digits.isascii() and digits.isdigit() else None


def billing_writes(prefix: str = "/billing", *, in_app_cancel: bool = False) -> frozenset[str]:
    """The billing routes' writes, in the demo's syntax (``"POST /api/v1/billing/checkout"``),
    for the read-only gate's allow-list (§3.3, §12.13): a lapsed payer may always pay,
    switch plan, open the portal and — with kastlan's ``in_app_cancel`` — cancel and resume.
    ``prefix`` is the router's as mounted, the app's own prefix included::

        BILLING_WRITES = billing_writes("/api/v1/billing", in_app_cancel=True) | {...}
    """
    base = prefix.rstrip("/")
    paths = ["checkout", "plan/preview", "plan", "portal", *(["cancel", "resume"] if in_app_cancel else [])]
    return frozenset(f"POST {base}/{path}" for path in paths)


class PlanState(NamedTuple):
    """A row's grant columns at one moment: what an operator's plan change moves (§6)."""

    plan_code: str
    status: str
    source: str
    comped_until: datetime | None
    trial_ends_at: datetime | None

    @classmethod
    def of(cls, row: SubscriptionRow) -> PlanState:
        """``row``'s state now, the status and the source as their stored words."""
        return cls(row.plan_code, str(row.status), str(row.source), row.comped_until, row.trial_ends_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanGrant[RowT: SubscriptionRow]:
    """What an operator's plan change did (§6, §14.12): the row before and after, the plan,
    whether a running beta was kept (§12.34), the grant's end as written and the payer's
    usage. :meth:`detail` is the contract's audit ``detail``; the answer is
    :meth:`~eifi1_server_kit.billing.PlanChangeResponse.of` of these fields."""

    row: RowT
    plan: PlanSpec
    #: The row before the change; ``None``: the payer had no row (the answer's
    #: ``previous_plan`` is ``null``, "Plan set to …").
    before: PlanState | None
    after: PlanState
    kept_beta: bool
    usage: Mapping[str, int] = field(default_factory=dict)

    @property
    def previous_plan(self) -> str | None:
        """The plan the row had, ``None`` without a row."""
        return None if self.before is None else self.before.plan_code

    @property
    def comped_until(self) -> datetime | None:
        """The grant's end as the row now holds it: ``None`` is no end — or a kept beta stored
        before the launch date was known, whose end the kit reads off the launch."""
        return self.after.comped_until

    @property
    def changed(self) -> bool:
        """Did the row move? Re-picking the same plan may still drop a grant's end or turn a
        trial into a grant, so the state is compared, not the plan (keksdose's audit AD-1)."""
        return self.before != self.after

    def detail(self) -> dict[str, object]:
        """The audit ``detail`` (§6): ``{from, to, comped_until, counts, kept_beta}``."""
        until = self.comped_until
        return {
            "from": self.previous_plan,
            "to": self.plan.code,
            "comped_until": until.isoformat() if until is not None else None,
            "counts": dict(self.usage),
            "kept_beta": self.kept_beta,
        }


class BillingService[RowT: SubscriptionRow]:
    """The payer's billing over the app's :class:`~eifi1_server_kit.billing.ports.SubscriptionStore`
    and the provider's port (see the module docstring for the refusals' order).

    * ``settings`` — the app's :class:`~eifi1_server_kit.billing.BillingSettings`: the price
      ids, the launch, the app's tag;
    * ``client`` — the app's module-level seam (§14.8), CALLED for each provider request, so a
      test that replaces the app's function reaches every call: pass
      ``lambda: billing_service.provider_client()``, not the function itself;
    * ``catalogue`` and ``sold`` — the plans, and the ones on sale where the catalogue keeps
      retired ones for the rows on them (keksdose's ``SOLD``); ``None``: every plan;
    * ``payer_prefix`` — the checkout's payer reference, ``"user"`` (keksdose,
      Kurvenschmiede) or ``"company"`` (kastlan): ``"user:42"``;
    * ``record_buyer`` — kastlan's buyer (§15.2.11): the checkout carries ``"user:<id>"`` of
      the person checking out, and the webhook stores it as ``provider_payer_user_id``;
    * ``default_currency`` — the overview's currency where neither the subscription nor the
      ``currency`` hook names one (§12.18): CHF.
    """

    def __init__(
        self,
        *,
        settings: BillingSettings,
        subscriptions: SubscriptionStore[RowT],
        client: Callable[[], BillingProviderClient],
        catalogue: Mapping[str, PlanSpec],
        sold: Collection[str] | None = None,
        hooks: BillingHooks | None = None,
        payer_prefix: str = "user",
        record_buyer: bool = False,
        default_currency: BillingCurrency = BillingCurrency.CHF,
        now: Clock = utc_now,
    ) -> None:
        self._settings = settings
        self._subscriptions = subscriptions
        self._client = client
        self._catalogue = catalogue
        self._sold = sold
        self._hooks = hooks or BillingHooks()
        self._payer_prefix = payer_prefix
        self._record_buyer = record_buyer
        self._default_currency = default_currency
        self._now = now

    # --- references -----------------------------------------------------------------------

    def payer_ref(self, payer_id: int) -> str:
        """The payer reference a checkout carries: ``"user:42"``, opaque to the provider."""
        return _ref(self._payer_prefix, payer_id)

    def payer_id_of(self, ref: str | None) -> int | None:
        """The payer id in a webhook's payer reference, ``None`` for another app's form."""
        return _ident(self._payer_prefix, ref)

    # --- reading ----------------------------------------------------------------------------

    def status(self) -> BillingStatus:
        """``GET /billing/status`` (§4): whether billing exists."""
        return BillingStatus(billing_enabled=self._settings.billing_enabled)

    async def _row(self, payer_id: int) -> RowT:
        row = await self._subscriptions.row_of(payer_id)
        if row is None:
            raise BillingError(BillingErrorCode.BILLING_NOT_CONFIGURED, "No subscription row for this payer")
        return row

    def _plan_of(self, row: RowT) -> PlanSpec:
        """The catalogue's plan for the row; a code the catalogue doesn't hold is the
        deployment's fault (a plan removed while rows are on it), 503."""
        try:
            plan = self._catalogue.get(normalize_plan(row.plan_code))
        except ValueError:
            plan = None
        if plan is None:
            raise BillingError(BillingErrorCode.BILLING_NOT_CONFIGURED, f"No plan {row.plan_code!r} in the catalogue")
        return plan

    def _currency(self, row: RowT, payer: BillingPayer) -> BillingCurrency | str:
        """The payer's currency (§4, §12.18): the subscription's, else the app's, else the
        default."""
        ref = self._settings.billing_price_ref(row.provider_price_id) if row.provider_price_id else None
        if ref is not None:
            return ref.currency
        if self._hooks.currency is not None:
            return self._hooks.currency(payer)
        return self._default_currency

    async def _buyer_view(self, row: RowT, payer_id: int, viewer_id: int) -> dict[str, Any]:
        """Who may open the portal (§16.2, §16.3), for ``from_row``: nothing where the row
        stores no buyer; else whether the viewer is the buyer, and the buyer's name for
        anyone else."""
        buyer = getattr(row, "provider_payer_user_id", None)
        if buyer is None:
            return {}
        if str(buyer) == str(viewer_id):
            return {"viewer_is_buyer": True}
        name = None if self._hooks.buyer_name is None else await self._hooks.buyer_name(payer_id, int(buyer))
        return {"viewer_is_buyer": False, "buyer_name": name}

    async def standing(self, payer: BillingPayer) -> BillingStanding | None:
        """The payer's standing for every member's write lock and banners (§3.3, §16.7 A):
        ``None`` while billing is off and without a row; the buyer's view only for whoever
        ``manages_billing``."""
        if not self._settings.billing_enabled:
            return None
        row = await self._subscriptions.row_of(payer.payer_id)
        if row is None:
            return None
        view = await self._buyer_view(row, payer.payer_id, payer.user_id) if payer.manages_billing else {}
        return BillingStanding.from_row(row, now=self._now(), launch=self._settings.billing_launch_at, **view)

    async def overview(self, payer: BillingPayer) -> BillingOverview:
        """``GET /billing/overview`` (§4): the payer's own row, plan, usage and currency."""
        row = await self._row(payer.payer_id)
        return BillingOverview.from_row(
            row,
            plan=self._plan_of(row),
            usage=await self._hooks.usage(payer.payer_id),
            currency=self._currency(row, payer),
            now=self._now(),
            launch=self._settings.billing_launch_at,
            price_ref=self._settings.billing_price_ref,
            **await self._buyer_view(row, payer.payer_id, payer.user_id),
        )

    def _on_sale(self) -> dict[str, PlanSpec]:
        if self._sold is None:
            return dict(self._catalogue)
        sold = {normalize_plan(code) for code in self._sold}
        return {code: plan for code, plan in self._catalogue.items() if code in sold}

    def plans(self) -> list[PlanOut]:
        """``GET /billing/plans`` (§4): the plans on sale, cheapest first, every price."""
        return plans_out(self._on_sale())

    async def payer_plans(self, payer: BillingPayer) -> list[PayerPlanOut]:
        """:meth:`plans`, each marked ``current`` when it is the payer's (kastlan)."""
        row = await self._subscriptions.row_of(payer.payer_id)
        current = None if row is None else row.plan_code.strip().lower()
        return [PayerPlanOut(**plan.model_dump(), current=plan.code == current) for plan in self.plans()]

    # --- the provider ---------------------------------------------------------------------

    async def checkout(self, payer: BillingPayer, request: CheckoutRequest) -> CheckoutAnswer:
        """The provider's checkout for one plan, interval and currency (§4, §14.2, §14.6)."""
        plan = sold_plan(self._catalogue, request, sold=self._sold)
        row = await self._row(payer.payer_id)
        require_new_checkout(row, self._now())
        price_id = self._settings.billing_price_id(plan.code, request.currency, request.interval)
        buyer = _ref(BUYER_PREFIX, payer.user_id) if self._record_buyer else None
        url = await self._client().checkout_url(
            price_id=price_id,
            custom_data=checkout_custom_data(
                self.payer_ref(payer.payer_id), app=self._settings.billing_app, buyer=buyer
            ),
            customer_id=row.provider_customer_id,
            locale=payer.locale,
            customer_email=payer.email,
        )
        return CheckoutAnswer(url=url)

    async def _switch(self, payer: BillingPayer, request: PlanSwitchRequest) -> tuple[str, str]:
        row = await self._row(payer.payer_id)
        require_plan_switch(row, self._now())
        price_id = switch_price(self._catalogue, row, request, self._settings, sold=self._sold)
        # require_plan_switch passed: the row is linked to a running subscription.
        return str(row.provider_subscription_id), price_id

    async def _answer(
        self, payer: BillingPayer, request: PlanSwitchRequest, answer: ProviderSwitchPreview
    ) -> PlanSwitchPreview:
        plan = self._catalogue[normalize_plan(request.plan)]
        return plan_switch_preview(answer, plan, await self._hooks.usage(payer.payer_id), interval=request.interval)

    async def preview_switch(self, payer: BillingPayer, request: PlanSwitchRequest) -> PlanSwitchPreview:
        """What a plan switch charges or credits now, and the next charge (§15.2.10)."""
        subscription_id, price_id = await self._switch(payer, request)
        answer = await self._client().preview_plan_change(subscription_id=subscription_id, price_id=price_id)
        return await self._answer(payer, request, answer)

    async def switch(self, payer: BillingPayer, request: PlanSwitchRequest) -> PlanSwitchPreview:
        """The switch, immediately and prorated (§15.2.10); the row follows through the
        provider's ``subscription.updated``."""
        subscription_id, price_id = await self._switch(payer, request)
        answer = await self._client().change_plan(subscription_id=subscription_id, price_id=price_id)
        return await self._answer(payer, request, answer)

    async def portal(self, payer: BillingPayer, request: PortalRequest | None = None) -> CheckoutAnswer:
        """A fresh portal link (§14.5, §16.2), never stored."""
        row = await self._row(payer.payer_id)
        require_portal_access(row, viewer_ref=str(payer.user_id))
        if row.provider_customer_id is None:
            raise BillingError(BillingErrorCode.BILLING_NOT_AT_PROVIDER)
        url = await self._client().portal_url(
            customer_id=row.provider_customer_id,
            subscription_id=row.provider_subscription_id,
            target=(request or PortalRequest()).target,
        )
        return CheckoutAnswer(url=url)

    async def cancel(self, payer: BillingPayer) -> None:
        """Cancel at the period's end, in the app (§16.2): kastlan's ``POST /billing/cancel``."""
        await cancel_at_period_end(await self._row(payer.payer_id), self._client())

    async def resume(self, payer: BillingPayer) -> None:
        """Undo a cancellation at the period's end (§16.8): ``POST /billing/resume``."""
        await resume_scheduled_cancel(await self._row(payer.payer_id), self._client())

    # --- the webhook ------------------------------------------------------------------------

    async def _load(self, event: NormalisedEvent) -> RowT | None:
        """The row an event is about: by its payer reference first, else by the provider's
        subscription id — never by the customer id (§15.2.11)."""
        payer_id = self.payer_id_of(event.payer_ref)
        row = None if payer_id is None else await self._subscriptions.row_of(payer_id)
        if row is None and event.subscription_ref is not None:
            row = await self._subscriptions.row_by_subscription(event.subscription_ref)
        return row

    async def _apply(self, event: NormalisedEvent, row: RowT, changes: dict[str, object]) -> None:
        written = dict(changes)
        buyer = _ident(BUYER_PREFIX, event.buyer) if self._record_buyer else None
        if buyer is not None:
            written["provider_payer_user_id"] = buyer
        await self._subscriptions.write(row, written)
        logger.info("billing: %s %s applied", event.provider, event.kind)

    async def receive(self, event: NormalisedEvent, events: EventStore) -> DispatchOutcome:
        """Record ``event`` and apply it (§5): layer 1's
        :func:`~eifi1_server_kit.billing.dispatch` over the app's stores, with the settings'
        prices and launch. The caller commits, or rolls back on an exception."""
        return await dispatch(
            event,
            events,
            self._apply,
            load=self._load,
            plan_for_price=self._settings.billing_plan_for_price,
            now=self._now(),
            launch=self._settings.billing_launch_at,
        )

    # --- the operator -----------------------------------------------------------------------

    async def grant_plan(self, payer_id: int, plan_code: str, *, comped_until: datetime | None) -> PlanGrant[RowT]:
        """An operator's plan or grant (§6): ``comped``, ``manual``, on the plan, until
        ``comped_until`` or without an end, the trial's end cleared (§14.17) — and **a
        running beta keeps its beta** (§12.34): given no ``comped_until``, a ``beta`` row
        whose grant holds moves its plan only. Works with billing off. A plan the catalogue
        doesn't hold is 422 ``billing_plan_not_sold``. A payer without a row gets one, as the
        grant (:class:`~eifi1_server_kit.billing.ports.NewSubscription`)."""
        try:
            plan = self._catalogue.get(normalize_plan(plan_code))
        except ValueError:
            plan = None
        if plan is None:
            raise BillingError(
                BillingErrorCode.BILLING_PLAN_NOT_SOLD, f"No plan {plan_code!r}: {', '.join(self._catalogue)}"
            )
        before: PlanState | None = None
        kept_beta = False
        row = await self._subscriptions.row_of(payer_id)
        if row is None:
            row = await self._subscriptions.add(
                NewSubscription(
                    payer_id=payer_id,
                    plan_code=plan.code,
                    status=SubscriptionStatus.COMPED,
                    source=SubscriptionSource.MANUAL,
                    comped_until=comped_until,
                )
            )
        else:
            before = PlanState.of(row)
            kept_beta = (
                comped_until is None
                and SubscriptionSource(row.source) is SubscriptionSource.BETA
                and grant_holds(row, self._now(), launch=self._settings.billing_launch_at)
            )
            changes: dict[str, object] = {"plan_code": plan.code}
            if not kept_beta:
                changes |= {
                    "status": SubscriptionStatus.COMPED.value,
                    "source": SubscriptionSource.MANUAL.value,
                    "comped_until": comped_until,
                    "trial_ends_at": None,
                }
            await self._subscriptions.write(row, changes)
        return PlanGrant(
            row=row,
            plan=plan,
            before=before,
            after=PlanState.of(row),
            kept_beta=kept_beta,
            usage=await self._hooks.usage(payer_id),
        )


# --- the notice job (§14.7) ------------------------------------------------------------------


class NoticeRun(NamedTuple):
    """What one run of :func:`send_billing_notices` did: notices owed, and mails sent."""

    owed: int
    sent: int


async def send_billing_notices[PayerT, RowT: NoticeRow](
    store: BillingNoticeStore[RowT],
    payer_of: Callable[[RowT], Awaitable[NoticePayer[PayerT] | None]],
    send: Callable[[OwedNotice[PayerT, RowT]], Awaitable[bool]],
    *,
    settings: BillingSettings,
    now: datetime | None = None,
) -> NoticeRun:
    """Mail every trial and grant end notice owed at ``now``, each once (§12.22, §14.7) —
    the job the three apps ran each their own way (Kurvenschmiede's, the most complete, is
    this one).

    1. Nothing, and no query, while billing is off: the scheduler's job answers 200 through
       the months before the launch.
    2. The store's rows (status ``trialing`` or ``comped``), each asked
       :func:`~eifi1_server_kit.billing.billing_notice_due` FIRST, so the app looks up the
       payer of the few rows owed something today (kastlan's order).
    3. ``payer_of(row)`` — the app's: whom to mail, and whether the account is deactivated
       or has a deletion request (sent nothing); ``None`` drops the row (a demo, a row
       without a payer).
    4. Per notice owed (:func:`~eifi1_server_kit.billing.billing_notices_owed`): the store
       CLAIMS the row (a run beside this one skips it), ``send(owed)`` mails it in the
       app's words and answers whether it went out, the marker is stored only then, and the
       store commits — per row, so a run that dies keeps what it sent. A mail that failed
       is owed again on the next run while the notice is due.

    ``send`` gets an :class:`~eifi1_server_kit.billing.OwedNotice`: ``payer``, ``kind``,
    ``ends_at`` (aware, UTC: the app writes the day in the reader's zone), ``days_left``.
    """
    if not settings.billing_enabled:
        return NoticeRun(owed=0, sent=0)
    moment = now or utc_now()
    launch = settings.billing_launch_at
    candidates: list[NoticeCandidate[PayerT, RowT]] = []
    for row in await store.rows():
        if billing_notice_due(row, moment, launch=launch, sent=row.billing_notice_sent) is None:
            continue
        found = await payer_of(row)
        if found is not None:
            candidates.append(
                NoticeCandidate(
                    payer=found.payer,
                    row=row,
                    sent=row.billing_notice_sent,
                    deactivated=found.deactivated,
                    deletion_requested=found.deletion_requested,
                )
            )
    owed = _billing_notices_owed(candidates, moment, settings=settings)
    sent = 0
    for notice in owed:
        if not await store.claim(notice.row, notice.key):
            continue
        if await send(notice):
            await store.mark_sent(notice.row, notice.key)
            sent += 1
        else:
            logger.warning("billing notice %s not sent; owed again on the next run", notice.kind)
        await store.commit()
    # A row skipped last may still be locked by this run: let it go now.
    await store.commit()
    logger.info("billing notices: %d owed, %d sent", len(owed), sent)
    return NoticeRun(owed=len(owed), sent=sent)
