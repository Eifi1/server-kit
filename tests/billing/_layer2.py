"""Billing layer 2's test catalogue and settings, synthetic: a garden planner's plans, prices and
fixture ids (no real customer, subscription or key)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from eifi1_server_kit.billing import BillingSettings, PlanSpec, plan_catalogue
from eifi1_server_kit.billing.ports import BillingHooks, BillingPayer
from eifi1_server_kit.billing.service import BillingService
from eifi1_server_kit.billing.testing import FakeBillingProvider, MemorySubscriptionStore

NOW = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
LAUNCH = datetime(2026, 6, 1, tzinfo=UTC)
SECRET = "pdl_ntfset_garden_test"

FREE = PlanSpec(code="free", limits={"beds": 1}, sort=0)
PRO = PlanSpec(
    code="pro",
    limits={"beds": 10},
    prices={("CHF", "year"): 7900, ("CHF", "month"): 790, ("EUR", "year"): 7900, ("EUR", "month"): 790},
    sort=1,
)
TEAM = PlanSpec(code="team", limits={"beds": None}, prices={("CHF", "year"): 19900, ("EUR", "year"): 19900}, sort=2)
#: Retired: still in the catalogue for the rows on it, sold no more where ``SOLD`` is given.
LEGACY = PlanSpec(code="legacy", limits={"beds": 3}, prices={("CHF", "year"): 1000}, sort=3)
PLANS = plan_catalogue([FREE, PRO, TEAM, LEGACY])
SOLD = ("free", "pro", "team")

#: Every price but PRO in EUR per month, which the catalogue sells and the settings lack: 503.
PRICE_IDS: dict[str, Any] = {
    "pro": {
        "CHF": {"year": ["pri_pro_chf_year", "pri_pro_chf_year_2025"], "month": "pri_pro_chf_month"},
        "EUR": {"year": "pri_pro_eur_year"},
    },
    "team": {"CHF": {"year": "pri_team_chf_year"}, "EUR": {"year": "pri_team_eur_year"}},
    "legacy": {"CHF": {"year": "pri_legacy_chf_year"}},
}


def settings(**fields: Any) -> BillingSettings:
    """Billing switched on with Paddle's sandbox, the garden's tag and its prices."""
    values: dict[str, Any] = {
        "billing_enabled": True,
        "billing_provider": "paddle",
        "billing_api_key": "pdl_sdbx_apikey_garden_test",
        "billing_webhook_secret": SECRET,
        "billing_app": "garden",
        "billing_price_ids": PRICE_IDS,
        "billing_launch_at": LAUNCH,
        **fields,
    }
    return BillingSettings(**values)


def payer(payer_id: int = 1, *, user_id: int | None = None, **fields: Any) -> BillingPayer:
    """A person who pays for themselves, unless ``user_id`` says someone acts for the payer."""
    values: dict[str, Any] = {"email": f"payer{payer_id}@example.com", "locale": "de-CH", **fields}
    return BillingPayer(payer_id=payer_id, user_id=payer_id if user_id is None else user_id, **values)


def service(
    store: MemorySubscriptionStore,
    provider: FakeBillingProvider | None = None,
    *,
    config: BillingSettings | None = None,
    hooks: BillingHooks | None = None,
    **options: Any,
) -> BillingService[Any]:
    """The service over ``store``, the fake provider and the settings, at :data:`NOW`."""
    fake = provider or FakeBillingProvider()
    return BillingService(
        settings=config or settings(),
        subscriptions=store,
        client=lambda: fake,
        catalogue=PLANS,
        hooks=hooks,
        now=lambda: NOW,
        **options,
    )
