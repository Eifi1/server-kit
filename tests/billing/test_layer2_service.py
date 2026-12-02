"""Billing layer 2's service over the in-memory stores: the payer's routes' flows and their
refusals in one order, the webhook's row lookup and writes, an operator's plan change, the
notice job, and the read-only gate's allow-list."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

import pytest

from eifi1_server_kit.billing import (
    BillingCurrency,
    BillingError,
    BillingErrorCode,
    BillingNoticeKind,
    CheckoutRequest,
    DispatchOutcome,
    OwedNotice,
    PaddleError,
    PlanSwitchRequest,
    PortalRequest,
    parse_webhook_event,
)
from eifi1_server_kit.billing.ports import BillingHooks, NoticePayer
from eifi1_server_kit.billing.service import (
    BillingService,
    NoticeRun,
    PlanState,
    billing_writes,
    send_billing_notices,
)
from eifi1_server_kit.billing.testing import (
    FakeBillingProvider,
    MemoryBillingEventStore,
    MemoryNoticeStore,
    MemorySubscription,
    MemorySubscriptionStore,
    check_billing_event_store,
    check_notice_store,
    check_subscription_store,
    paddle_event,
)
from tests.billing._layer2 import LAUNCH, NOW, SOLD, payer, service, settings

RUNNING: dict[str, Any] = {
    "status": "active",
    "source": "provider",
    "provider_customer_id": "ctm_garden_1",
    "provider_subscription_id": "sub_garden_1",
    "provider_price_id": "pri_pro_chf_year",
    "current_period_end": NOW + timedelta(days=200),
}


async def _refused(call: Any, code: BillingErrorCode) -> None:
    with pytest.raises(BillingError) as caught:
        await call
    assert caught.value.code is code


def _hooks(**usage: int) -> BillingHooks:
    async def counted(payer_id: int) -> Mapping[str, int]:
        return {"beds": usage.get(f"p{payer_id}", 0)}

    return BillingHooks(usage=counted)


# ── the in-memory stores keep their ports' promises ─────────────────────────


async def test_the_in_memory_stores_keep_their_ports_promises() -> None:
    store = MemorySubscriptionStore()
    await check_subscription_store(store, payer_id=1, other_payer_id=2)
    events = MemoryBillingEventStore()
    await check_billing_event_store(events)
    assert (events.commits, events.rollbacks) == (1, 1)
    other = MemorySubscriptionStore()
    await check_notice_store(MemoryNoticeStore(other), other, payer_id=1, other_payer_id=2)


async def test_a_failing_promise_names_itself() -> None:
    class Lenient(MemorySubscriptionStore):
        async def write(self, row: MemorySubscription, changes: Mapping[str, object]) -> None:
            for name, value in changes.items():
                if name != "no_such_column":
                    setattr(row, name, getattr(value, "value", value))

    with pytest.raises(AssertionError, match="a column the row doesn't have"):
        await check_subscription_store(Lenient(), payer_id=1, other_payer_id=2)

    class Forgetful(MemoryBillingEventStore):
        async def record(self, event: Any, *, received_at: Any) -> None:
            self._pending[(str(event.provider), event.event_id)] = {}

    with pytest.raises(AssertionError, match="a second delivery"):
        await check_billing_event_store(Forgetful())


async def test_a_memory_event_marks_processed_whether_committed_or_not() -> None:
    events = MemoryBillingEventStore()
    event = parse_webhook_event("paddle", _raw("renewal", "user:1"))
    assert event is not None
    await events.record(event, received_at=NOW)
    await events.commit()
    await events.mark_processed(event.provider, event.event_id, processed_at=NOW)
    assert events.events[("paddle", event.event_id)]["processed_at"] == NOW


# ── reading ──────────────────────────────────────────────────────────────────


async def test_the_status_says_whether_billing_exists() -> None:
    store = MemorySubscriptionStore()
    assert service(store).status().billing_enabled is True
    assert service(store, config=settings(billing_enabled=False)).status().billing_enabled is False


async def test_a_payer_without_a_row_is_the_deployments_fault() -> None:
    billing = service(MemorySubscriptionStore())
    for call in (
        billing.overview(payer()),
        billing.checkout(payer(), CheckoutRequest(plan="pro", interval="year", currency="CHF")),
        billing.preview_switch(payer(), PlanSwitchRequest(plan="team", interval="year")),
        billing.switch(payer(), PlanSwitchRequest(plan="team", interval="year")),
        billing.portal(payer()),
        billing.cancel(payer()),
        billing.resume(payer()),
    ):
        await _refused(call, BillingErrorCode.BILLING_NOT_CONFIGURED)


@pytest.mark.parametrize("code", ["gone", "Not a code!"])
async def test_a_row_on_a_plan_the_catalogue_lost_is_the_deployments_fault(code: str) -> None:
    store = MemorySubscriptionStore()
    store.put(1, plan_code=code)
    await _refused(service(store).overview(payer()), BillingErrorCode.BILLING_NOT_CONFIGURED)


async def test_the_overview_is_the_payers_own_with_its_usage_and_currency() -> None:
    store = MemorySubscriptionStore()
    store.put(1, status="trialing", source="trial", trial_ends_at=NOW + timedelta(days=12))
    answer = await service(store, hooks=_hooks(p1=4)).overview(payer())
    assert answer.model_dump(mode="json") == {
        "plan": "pro",
        "status": "trialing",
        "source": "trial",
        "in_good_standing": True,
        "trial_ends_at": "2026-11-13T09:00:00Z",
        "comped_until": None,
        "current_period_end": None,
        "cancel_at_period_end": False,
        "limits": {"beds": 10},
        "usage": {"beds": 4},
        "currency": "CHF",
        "at_provider": False,
        "paid": None,
        "switching": False,
        "portal": "open",
        "buyer_name": None,
    }


async def test_the_currency_is_the_subscriptions_then_the_apps_then_the_default() -> None:
    store = MemorySubscriptionStore()
    row = store.put(1, **{**RUNNING, "provider_price_id": "pri_pro_eur_year"})
    by_locale = BillingHooks(currency=lambda found: "EUR" if found.locale == "fr" else "CHF")
    assert (await service(store, hooks=by_locale).overview(payer())).currency == "EUR"
    row.provider_price_id = "pri_unknown"
    assert (await service(store, hooks=by_locale).overview(payer(locale="fr"))).currency == "EUR"
    assert (await service(store, hooks=by_locale).overview(payer())).currency == "CHF"
    assert (await service(store, default_currency=BillingCurrency.EUR).overview(payer())).currency == "EUR"
    overview = await service(store).overview(payer())
    assert overview.paid is None and overview.at_provider and overview.switching


async def test_a_stored_buyer_opens_the_portal_for_themselves_only() -> None:
    store = MemorySubscriptionStore()
    store.put(7, **RUNNING, provider_payer_user_id=42)
    named: list[tuple[int, int]] = []

    async def buyer_name(payer_id: int, buyer_id: int) -> str | None:
        named.append((payer_id, buyer_id))
        return "Ada Lovelace"

    hooks = BillingHooks(buyer_name=buyer_name)
    buyer = await service(store, hooks=hooks).overview(payer(7, user_id=42))
    assert (buyer.portal, buyer.buyer_name, named) == ("open", None, [])
    colleague = await service(store, hooks=hooks).overview(payer(7, user_id=43))
    assert (colleague.portal, colleague.buyer_name, named) == ("buyer_only", "Ada Lovelace", [(7, 42)])
    unnamed = await service(store).overview(payer(7, user_id=43))
    assert (unnamed.portal, unnamed.buyer_name) == ("buyer_only", None)


async def test_the_standing_names_the_buyer_only_to_whoever_manages_billing() -> None:
    store = MemorySubscriptionStore()
    store.put(7, **RUNNING, provider_payer_user_id=42)
    hooks = BillingHooks(buyer_name=lambda payer_id, buyer_id: _name("Ada Lovelace"))
    admin = await service(store, hooks=hooks).standing(payer(7, user_id=43))
    assert admin is not None and (admin.portal, admin.buyer_name, admin.status) == (
        "buyer_only",
        "Ada Lovelace",
        "active",
    )
    staff = await service(store, hooks=hooks).standing(payer(7, user_id=43, manages_billing=False))
    assert staff is not None and (staff.portal, staff.buyer_name) == ("open", None)
    assert await service(store).standing(payer(8)) is None
    assert await service(store, config=settings(billing_enabled=False)).standing(payer(7)) is None


async def _name(name: str) -> str | None:
    return name


async def test_the_plans_are_the_ones_on_sale_and_may_mark_the_payers() -> None:
    store = MemorySubscriptionStore()
    assert [plan.code for plan in service(store).plans()] == ["free", "pro", "team", "legacy"]
    on_sale = service(store, sold=SOLD)
    assert [plan.code for plan in on_sale.plans()] == ["free", "pro", "team"]
    assert [plan.current for plan in await on_sale.payer_plans(payer())] == [False, False, False]
    store.put(1, plan_code=" Team ")
    marked = await on_sale.payer_plans(payer())
    assert [(plan.code, plan.current) for plan in marked] == [("free", False), ("pro", False), ("team", True)]
    assert marked[1].prices == {"CHF": {"month": 790, "year": 7900}, "EUR": {"month": 790, "year": 7900}}


# ── the provider ─────────────────────────────────────────────────────────────


async def test_a_checkout_refuses_in_the_kits_order() -> None:
    store = MemorySubscriptionStore()
    billing = service(store, sold=SOLD)
    retired = CheckoutRequest(plan="legacy", interval="year", currency="CHF")
    await _refused(billing.checkout(payer(), retired), BillingErrorCode.BILLING_PLAN_NOT_SOLD)
    pro = CheckoutRequest(plan="pro", interval="year", currency="CHF")
    await _refused(billing.checkout(payer(), pro), BillingErrorCode.BILLING_NOT_CONFIGURED)
    row = store.put(1, **RUNNING)
    await _refused(billing.checkout(payer(), pro), BillingErrorCode.BILLING_ALREADY_SUBSCRIBED)
    row.cancel_at_period_end = True
    unpriced = CheckoutRequest(plan="pro", interval="month", currency="EUR")
    await _refused(billing.checkout(payer(), unpriced), BillingErrorCode.BILLING_NOT_CONFIGURED)


async def test_a_checkout_carries_the_payer_the_app_the_customer_and_the_language() -> None:
    store = MemorySubscriptionStore()
    store.put(1)
    provider = FakeBillingProvider()
    answer = await service(store, provider).checkout(
        payer(), CheckoutRequest(plan="PRO", interval="Year", currency="chf")
    )
    assert answer.url == "https://checkout.example/txn_test"
    assert provider.checkouts == [
        {
            "price_id": "pri_pro_chf_year",
            "custom_data": {"payer_ref": "user:1", "app": "garden"},
            "customer_id": "ctm_fake_1",
            "locale": "de-CH",
            "customer_email": "payer1@example.com",
        }
    ]


async def test_a_company_checkout_names_its_buyer() -> None:
    store = MemorySubscriptionStore()
    store.put(7, provider_customer_id="ctm_company_7")
    provider = FakeBillingProvider()
    billing = service(store, provider, payer_prefix="company", record_buyer=True)
    await billing.checkout(
        payer(7, user_id=42, locale=None), CheckoutRequest(plan="team", interval="year", currency="EUR")
    )
    (checkout,) = provider.checkouts
    assert checkout["custom_data"] == {"payer_ref": "company:7", "app": "garden", "buyer": "user:42"}
    assert (checkout["customer_id"], checkout["locale"], checkout["price_id"]) == (
        "ctm_company_7",
        None,
        "pri_team_eur_year",
    )


async def test_a_plan_switch_refuses_in_the_kits_order_and_answers_the_figures() -> None:
    store = MemorySubscriptionStore()
    row = store.put(1, status="comped", source="beta")
    provider = FakeBillingProvider()
    billing = service(store, provider, sold=SOLD, hooks=_hooks(p1=12))
    team = PlanSwitchRequest(plan="team", interval="year")
    await _refused(billing.preview_switch(payer(), team), BillingErrorCode.BILLING_NOT_SUBSCRIBED)
    for name, value in RUNNING.items():
        setattr(row, name, value)
    await _refused(
        billing.switch(payer(), PlanSwitchRequest(plan="legacy", interval="year")),
        BillingErrorCode.BILLING_PLAN_NOT_SOLD,
    )
    await _refused(
        billing.switch(payer(), PlanSwitchRequest(plan="pro", interval="year")),
        BillingErrorCode.BILLING_PLAN_UNCHANGED,
    )
    preview = await billing.preview_switch(payer(), team)
    assert (preview.plan, preview.interval, preview.over_limit, preview.usage) == ("team", "year", [], {"beds": 12})
    assert provider.previews == [{"subscription_id": "sub_garden_1", "price_id": "pri_team_chf_year"}]
    row.provider_price_id = "pri_team_chf_year"
    down = await billing.switch(payer(), PlanSwitchRequest(plan="pro", interval="month"))
    assert (down.plan, down.over_limit, down.limits, down.now_minor) == ("pro", ["beds"], {"beds": 10}, 1000)
    assert provider.switches == [{"subscription_id": "sub_garden_1", "price_id": "pri_pro_chf_month"}]


async def test_the_portal_is_for_the_buyer_and_a_payer_the_provider_knows() -> None:
    store = MemorySubscriptionStore()
    row = store.put(7, status="comped", source="beta")
    provider = FakeBillingProvider()
    billing = service(store, provider)
    await _refused(billing.portal(payer(7)), BillingErrorCode.BILLING_NOT_AT_PROVIDER)
    for name, value in RUNNING.items():
        setattr(row, name, value)
    row.provider_payer_user_id = 42
    await _refused(billing.portal(payer(7, user_id=43)), BillingErrorCode.BILLING_PORTAL_BUYER_ONLY)
    assert (await billing.portal(payer(7, user_id=42))).url == "https://portal.example/ctm_test"
    await billing.portal(payer(7, user_id=42), PortalRequest(target="cancel"))
    assert [portal["target"] for portal in provider.portals] == ["overview", "cancel"]


async def test_cancel_and_resume_ask_the_provider_only_when_there_is_something_to_do() -> None:
    store = MemorySubscriptionStore()
    row = store.put(7, **RUNNING)
    provider = FakeBillingProvider()
    billing = service(store, provider)
    await billing.resume(payer(7))
    await billing.cancel(payer(7))
    row.cancel_at_period_end = True
    await billing.cancel(payer(7))
    await billing.resume(payer(7))
    assert provider.cancels == [{"subscription_id": "sub_garden_1", "immediately": False}]
    assert provider.resumes == [{"subscription_id": "sub_garden_1"}]
    failing = service(store, FakeBillingProvider(fail=True))
    with pytest.raises(PaddleError):
        await failing.resume(payer(7))


# ── the webhook ──────────────────────────────────────────────────────────────


def _raw(step: Any, payer_ref: str, **fields: Any) -> bytes:
    event = paddle_event(
        step,
        payer_ref=payer_ref,
        price_id=fields.pop("price_id", "pri_team_chf_year"),
        app="garden",
        at=NOW - timedelta(minutes=5),
        **fields,
    )
    return json.dumps(event).encode()


async def _receive(
    billing: BillingService[Any], raw: bytes, events: MemoryBillingEventStore | None = None
) -> DispatchOutcome:
    event = parse_webhook_event("paddle", raw, app="garden")
    assert event is not None
    return await billing.receive(event, events or MemoryBillingEventStore())


async def test_an_event_lands_on_the_payer_by_reference_then_by_subscription() -> None:
    store = MemorySubscriptionStore()
    row = store.put(1, status="trialing", source="trial", trial_ends_at=NOW)
    events = MemoryBillingEventStore()
    billing = service(store)
    outcome = await _receive(billing, _raw("checkout", "user:1", subscription_id="sub_new"), events)
    assert outcome is DispatchOutcome.APPLIED
    assert (row.status, row.source, row.plan_code, row.provider, row.provider_subscription_id) == (
        "active",
        "provider",
        "team",
        "paddle",
        "sub_new",
    )
    assert row.provider_price_id == "pri_team_chf_year" and row.provider_payer_user_id is None
    # Another app's reference form, or none this app reads: the subscription id finds it.
    renewal = _raw("renewal", "company:1", subscription_id="sub_new", price_id="pri_pro_chf_year")
    assert await _receive(billing, renewal, events) is DispatchOutcome.APPLIED
    assert row.plan_code == "pro"
    stray = _raw("renewal", "user:²", subscription_id="sub_elsewhere", event_id="evt_stray")
    assert await _receive(billing, stray, events) is DispatchOutcome.NO_PAYER


async def test_a_company_event_stores_its_buyer() -> None:
    store = MemorySubscriptionStore()
    row = store.put(7)
    billing = service(store, payer_prefix="company", record_buyer=True)
    event = paddle_event("checkout", payer_ref="company:7", price_id="pri_team_chf_year", app="garden", at=NOW)
    event["data"]["custom_data"]["buyer"] = "user:42"
    assert await _receive(billing, json.dumps(event).encode()) is DispatchOutcome.APPLIED
    assert (row.provider_payer_user_id, row.status) == (42, "active")
    event["event_id"], event["data"]["custom_data"]["buyer"] = "evt_second", "someone"
    assert await _receive(billing, json.dumps(event).encode()) is DispatchOutcome.APPLIED
    assert row.provider_payer_user_id == 42


# ── the operator ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("code", ["platinum", "Not a code!"])
async def test_a_plan_the_catalogue_lacks_is_not_granted(code: str) -> None:
    await _refused(
        service(MemorySubscriptionStore()).grant_plan(1, code, comped_until=None),
        BillingErrorCode.BILLING_PLAN_NOT_SOLD,
    )


async def test_a_grant_on_a_trial_ends_the_trial_and_says_what_moved() -> None:
    store = MemorySubscriptionStore()
    store.put(1, plan_code="free", status="trialing", source="trial", trial_ends_at=NOW + timedelta(days=3))
    until = NOW + timedelta(days=90)
    grant = await service(store, hooks=_hooks(p1=12)).grant_plan(1, "PRO", comped_until=until)
    assert (grant.previous_plan, grant.plan.code, grant.kept_beta, grant.changed) == ("free", "pro", False, True)
    assert grant.after == PlanState("pro", "comped", "manual", until, None)
    assert grant.detail() == {
        "from": "free",
        "to": "pro",
        "comped_until": "2027-01-30T09:00:00+00:00",
        "counts": {"beds": 12},
        "kept_beta": False,
    }
    again = await service(store).grant_plan(1, "pro", comped_until=until)
    assert again.changed is False and again.row is grant.row


async def test_a_running_beta_keeps_its_end_unless_one_is_named() -> None:
    store = MemorySubscriptionStore()
    row = store.put(1, plan_code="free", status="comped", source="beta")
    billing = service(store)
    kept = await billing.grant_plan(1, "team", comped_until=None)
    assert (kept.kept_beta, row.plan_code, row.status, row.source, kept.comped_until) == (
        True,
        "team",
        "comped",
        "beta",
        None,
    )
    assert kept.detail()["comped_until"] is None
    named = await billing.grant_plan(1, "team", comped_until=LAUNCH + timedelta(days=30))
    assert (named.kept_beta, row.source) == (False, "manual")


async def test_a_grant_for_a_payer_without_a_row_makes_it() -> None:
    store = MemorySubscriptionStore()
    grant = await service(store).grant_plan(5, "pro", comped_until=None)
    assert (grant.previous_plan, grant.before, grant.changed, grant.usage) == (None, None, True, {})
    assert store.rows[5] is grant.row and (grant.row.status, grant.row.source) == ("comped", "manual")


# ── the read-only gate's allow-list ──────────────────────────────────────────


def test_the_billing_writes_are_the_payers_posts() -> None:
    assert billing_writes() == {
        "POST /billing/checkout",
        "POST /billing/plan/preview",
        "POST /billing/plan",
        "POST /billing/portal",
    }
    assert billing_writes("/api/v1/billing/", in_app_cancel=True) >= {
        "POST /api/v1/billing/cancel",
        "POST /api/v1/billing/resume",
        "POST /api/v1/billing/checkout",
    }


# ── the notice job ───────────────────────────────────────────────────────────


class _Untouchable(MemoryNoticeStore):
    async def rows(self) -> Sequence[MemorySubscription]:
        raise AssertionError("no query while billing is off")


async def test_the_notice_job_does_nothing_while_billing_is_off() -> None:
    store = MemorySubscriptionStore()
    run = await send_billing_notices(
        _Untouchable(store), _payer_of({}), _sender([]), settings=settings(billing_enabled=False), now=NOW
    )
    assert run == NoticeRun(owed=0, sent=0)


def _payer_of(payers: dict[int, NoticePayer[str]]) -> Any:
    async def payer_of(row: MemorySubscription) -> NoticePayer[str] | None:
        return payers.get(row.payer_id)

    return payer_of


def _sender(sent: list[OwedNotice[str, MemorySubscription]], *, fails: str | None = None) -> Any:
    async def send(owed: OwedNotice[str, MemorySubscription]) -> bool:
        sent.append(owed)
        return owed.payer != fails

    return send


async def test_the_notice_job_mails_each_owed_notice_once(caplog: pytest.LogCaptureFixture) -> None:
    store = MemorySubscriptionStore()
    ending = NOW + timedelta(days=3)
    owed_row = store.put(1, status="trialing", source="trial", trial_ends_at=ending)
    store.put(2, status="trialing", source="trial", trial_ends_at=ending)  # no payer: a demo
    store.put(3, status="trialing", source="trial", trial_ends_at=ending)  # deactivated
    held = store.put(4, status="trialing", source="trial", trial_ends_at=ending)  # another run holds it
    failed = store.put(5, status="trialing", source="trial", trial_ends_at=ending)  # the mail fails
    store.put(6, status="trialing", source="trial", trial_ends_at=NOW + timedelta(days=20))  # not yet
    store.put(7, status="active", source="provider")  # never
    notices = MemoryNoticeStore(store)
    notices.held.add(held.id)
    payers = {
        1: NoticePayer("ada"),
        3: NoticePayer("grace", deactivated=True),
        4: NoticePayer("hedy"),
        5: NoticePayer("joan"),
        6: NoticePayer("mary"),
    }
    sent: list[OwedNotice[str, MemorySubscription]] = []
    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.billing"):
        run = await send_billing_notices(
            notices, _payer_of(payers), _sender(sent, fails="joan"), settings=settings(), now=NOW
        )
    assert run == NoticeRun(owed=3, sent=1)
    assert [(owed.payer, owed.kind, owed.days_left) for owed in sent] == [
        ("ada", BillingNoticeKind.TRIAL_ENDING, 3),
        ("joan", BillingNoticeKind.TRIAL_ENDING, 3),
    ]
    assert owed_row.billing_notice_sent == "trial_ending:2026-11-04T09:00Z" and failed.billing_notice_sent is None
    assert "owed again on the next run" in caplog.text
    assert notices.commits == 3
    again = await send_billing_notices(notices, _payer_of(payers), _sender([]), settings=settings(), now=NOW)
    assert again == NoticeRun(owed=2, sent=1) and failed.billing_notice_sent == owed_row.billing_notice_sent
