"""Billing's routes as an app mounts them: ``/billing`` (the payer's), ``/webhooks/{provider}``
and the operator's ``/admin`` plans — the apps' paths, bodies, answers and refusal codes, in
the kit's order (the demo, the app's payer, the switch, the body, the service).

No ``from __future__ import annotations``: FastAPI reads the dependencies below.
"""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI, Header, HTTPException

from eifi1_server_kit.app_routes import DeferredRouter, mount
from eifi1_server_kit.billing import BillingSettings, PlanChangeResponse
from eifi1_server_kit.billing.ports import BillingHooks, BillingPayer, PlanTarget
from eifi1_server_kit.billing.router import (
    BillingDeps,
    billing_admin_router,
    billing_router,
    billing_webhook_router,
    no_billing_hooks,
)
from eifi1_server_kit.billing.service import PlanGrant
from eifi1_server_kit.billing.testing import (
    FakeBillingProvider,
    MemoryBillingEventStore,
    MemorySubscription,
    MemorySubscriptionStore,
    paddle_event,
    sign_paddle,
)
from eifi1_server_kit.demo import refuse_demo
from eifi1_server_kit.errors import install_contract_error_handlers
from tests.billing._layer2 import NOW, PLANS, SECRET, SOLD, settings

RUNNING: dict[str, Any] = {
    "status": "active",
    "source": "provider",
    "provider_customer_id": "ctm_garden_1",
    "provider_subscription_id": "sub_garden_1",
    "provider_price_id": "pri_pro_chf_year",
    "current_period_end": NOW + timedelta(days=200),
}


@dataclass
class Person:
    id: int
    role: str = "member"
    is_demo: bool = False
    company: int = 7


@dataclass
class World:
    """One app: its people by token, the stores, the provider, the settings, the trail."""

    config: BillingSettings = field(default_factory=settings)
    store: MemorySubscriptionStore = field(default_factory=MemorySubscriptionStore)
    events: MemoryBillingEventStore = field(default_factory=MemoryBillingEventStore)
    provider: FakeBillingProvider = field(default_factory=FakeBillingProvider)
    people: dict[str, Person] = field(default_factory=dict)
    trail: list[tuple[Any, PlanTarget, PlanGrant[Any]]] = field(default_factory=list)
    usage: dict[int, int] = field(default_factory=dict)

    def person(self, token: str, **values: Any) -> Person:
        found = self.people[token] = Person(**values)
        return found

    async def viewer(self, authorization: Annotated[str | None, Header()] = None) -> Person:
        found = self.people.get((authorization or "").removeprefix("Bearer "))
        if found is None:
            raise HTTPException(401, "Not signed in")
        return found

    def deps(self, **options: Any) -> BillingDeps:
        world = self

        async def viewer(authorization: Annotated[str | None, Header()] = None) -> Person:
            return await world.viewer(authorization)

        async def payer(person: Annotated[Person, Depends(viewer)]) -> BillingPayer:
            if person.role == "reviewer":
                raise HTTPException(404, "No subscription for this account")
            return BillingPayer(
                payer_id=person.id, user_id=person.id, email=f"p{person.id}@example.com", locale="fr", account=person
            )

        async def company_payer(person: Annotated[Person, Depends(viewer)]) -> BillingPayer:
            if person.role != "admin":
                raise HTTPException(403, "Admins only")
            return BillingPayer(payer_id=person.company, user_id=person.id, email=f"p{person.id}@example.com")

        async def standing(person: Annotated[Person, Depends(viewer)]) -> BillingPayer | None:
            if person.is_demo:
                return None
            return BillingPayer(payer_id=person.company, user_id=person.id, manages_billing=person.role == "admin")

        def demo_guard(what: str) -> Any:
            async def guard(person: Annotated[Person, Depends(viewer)]) -> None:
                refuse_demo(person.is_demo, what)

            return guard

        async def subscriptions() -> MemorySubscriptionStore:
            return world.store

        async def events() -> MemoryBillingEventStore:
            return world.events

        async def counted(payer_id: int) -> Mapping[str, int]:
            return {"beds": world.usage.get(payer_id, 0)}

        async def plan_changed(admin: Any, target: PlanTarget, grant: PlanGrant[Any]) -> None:
            world.trail.append((admin, target, grant))

        async def buyer_name(payer_id: int, buyer_id: int) -> str | None:
            return f"Buyer {buyer_id} of {payer_id}"

        async def hooks() -> BillingHooks:
            return BillingHooks(usage=counted, plan_changed=plan_changed, buyer_name=buyer_name)

        async def admin(person: Annotated[Person, Depends(viewer)]) -> Person:
            if person.role != "admin":
                raise HTTPException(403, "Admins only")
            return person

        async def plan_target(user_id: int) -> PlanTarget:
            if user_id == 404:
                raise HTTPException(404, "No such account")
            return PlanTarget(payer_id=user_id, email=f"p{user_id}@example.com", answer={"user_id": user_id})

        company = options.pop("company", False)
        values: dict[str, Any] = {
            "settings": lambda: world.config,
            "viewer": viewer,
            "payer": company_payer if company else payer,
            "subscriptions": subscriptions,
            "client": lambda: world.provider,
            "catalogue": PLANS,
            "hooks": hooks,
            "demo_guard": demo_guard,
            "events": events,
            "admin": admin,
            "plan_target": plan_target,
            "now": lambda: NOW,
            **options,
        }
        if company:
            values.setdefault("standing", standing)
        return BillingDeps(**values)


def _client(app: FastAPI) -> httpx.AsyncClient:
    install_contract_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _app(*routers: DeferredRouter) -> httpx.AsyncClient:
    app = FastAPI()
    for router in routers:
        mount(app, router, prefix="/api/v1")
    return _client(app)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _code(response: httpx.Response) -> tuple[int, Any]:
    return response.status_code, response.json().get("code")


@pytest.fixture
def world() -> World:
    found = World()
    found.person("ada", id=1)
    found.person("demo", id=2, is_demo=True)
    found.person("rev", id=3, role="reviewer")
    found.person("root", id=9, role="admin")
    return found


# ── /billing ──────────────────────────────────────────────────────────────────


async def test_the_status_answers_everyone_signed_in_billing_on_or_off(world: World) -> None:
    async with _app(billing_router(world.deps())) as client:
        assert (await client.get("/api/v1/billing/status")).status_code == 401
        for token in ("ada", "demo", "rev"):
            answer = await client.get("/api/v1/billing/status", headers=_auth(token))
            assert (answer.status_code, answer.json()) == (200, {"billing_enabled": True})
        world.config = settings(billing_enabled=False)
        answer = await client.get("/api/v1/billing/status", headers=_auth("ada"))
        assert answer.json() == {"billing_enabled": False}


async def test_switched_off_billing_is_not_there_but_for_its_status(world: World) -> None:
    world.config = settings(billing_enabled=False)
    world.store.put(1)
    async with _app(billing_router(world.deps(in_app_cancel=True))) as client:
        for method, path in (
            ("GET", "overview"),
            ("GET", "plans"),
            ("POST", "checkout"),
            ("POST", "plan/preview"),
            ("POST", "plan"),
            ("POST", "portal"),
            ("POST", "cancel"),
            ("POST", "resume"),
        ):
            # No body: the switch answers before the body is read (kastlan's sweep).
            answer = await client.request(method, f"/api/v1/billing/{path}", headers=_auth("ada"))
            assert _code(answer) == (404, "billing_disabled"), path
            demo = await client.request(method, f"/api/v1/billing/{path}", headers=_auth("demo"))
            assert _code(demo) == (403, "demo_refused"), path
    assert (world.provider.checkouts, world.provider.portals) == ([], [])


async def test_a_non_payer_is_the_apps_to_refuse(world: World) -> None:
    async with _app(billing_router(world.deps())) as client:
        answer = await client.get("/api/v1/billing/overview", headers=_auth("rev"))
        assert (answer.status_code, answer.json()) == (404, {"detail": "No subscription for this account"})
        missing = await client.get("/api/v1/billing/overview", headers=_auth("ada"))
        assert _code(missing) == (503, "billing_not_configured")


async def test_the_payers_overview_plans_checkout_switch_and_portal(world: World) -> None:
    world.store.put(1, **RUNNING)
    world.usage[1] = 4
    async with _app(billing_router(world.deps(sold=SOLD))) as client:
        overview = (await client.get("/api/v1/billing/overview", headers=_auth("ada"))).json()
        assert (overview["plan"], overview["usage"], overview["paid"], overview["switching"]) == (
            "pro",
            {"beds": 4},
            {"plan": "pro", "interval": "year", "currency": "CHF"},
            True,
        )
        plans = (await client.get("/api/v1/billing/plans", headers=_auth("ada"))).json()
        assert [plan["code"] for plan in plans] == ["free", "pro", "team"] and "current" not in plans[0]
        checkout = await client.post(
            "/api/v1/billing/checkout",
            json={"plan": "pro", "interval": "year", "currency": "CHF"},
            headers=_auth("ada"),
        )
        assert _code(checkout) == (409, "billing_already_subscribed")
        bad = await client.post("/api/v1/billing/checkout", json={"plan": "pro"}, headers=_auth("ada"))
        assert bad.status_code == 422
        preview = await client.post(
            "/api/v1/billing/plan/preview", json={"plan": "team", "interval": "year"}, headers=_auth("ada")
        )
        assert preview.status_code == 200 and preview.json()["plan"] == "team"
        switch = await client.post(
            "/api/v1/billing/plan", json={"plan": "pro", "interval": "year"}, headers=_auth("ada")
        )
        assert _code(switch) == (409, "billing_plan_unchanged")
        portal = await client.post("/api/v1/billing/portal", headers=_auth("ada"))
        assert portal.json() == {"url": "https://portal.example/ctm_test"}
        cancel = await client.post("/api/v1/billing/portal", json={"target": "cancel"}, headers=_auth("ada"))
        assert cancel.status_code == 200
        assert (await client.post("/api/v1/billing/cancel", headers=_auth("ada"))).status_code in (404, 405)
    assert [portal["target"] for portal in world.provider.portals] == ["overview", "cancel"]
    assert world.provider.previews == [{"subscription_id": "sub_garden_1", "price_id": "pri_team_chf_year"}]


async def test_a_checkout_answers_the_providers_page(world: World) -> None:
    world.store.put(1)
    async with _app(billing_router(world.deps())) as client:
        answer = await client.post(
            "/api/v1/billing/checkout",
            json={"plan": "pro", "interval": "year", "currency": "EUR"},
            headers=_auth("ada"),
        )
    assert answer.json() == {"url": "https://checkout.example/txn_test"}
    assert world.provider.checkouts[0]["custom_data"] == {"payer_ref": "user:1", "app": "garden"}
    assert world.provider.checkouts[0]["locale"] == "fr"


async def test_a_company_cancels_and_resumes_in_the_app_and_sees_its_buyer(world: World) -> None:
    row = world.store.put(7, **RUNNING, provider_payer_user_id=9)
    world.person("eve", id=10, role="admin")
    world.person("staff", id=11)
    deps = world.deps(company=True, in_app_cancel=True, mark_current_plan=True, payer_prefix="company")
    async with _app(billing_router(deps)) as client:
        staff = await client.get("/api/v1/billing/status", headers=_auth("staff"))
        assert staff.json()["standing"]["portal"] == "open" and staff.json()["standing"]["buyer_name"] is None
        other = (await client.get("/api/v1/billing/status", headers=_auth("eve"))).json()
        assert other["standing"] == {
            "status": "active",
            "in_good_standing": True,
            "trial_ends_at": None,
            "comped_until": None,
            "portal": "buyer_only",
            "buyer_name": "Buyer 9 of 7",
        }
        demo = await client.get("/api/v1/billing/status", headers=_auth("demo"))
        assert demo.json() == {"billing_enabled": True, "standing": None}
        assert _code(await client.get("/api/v1/billing/overview", headers=_auth("staff")))[0] == 403
        plans = (await client.get("/api/v1/billing/plans", headers=_auth("eve"))).json()
        assert [(plan["code"], plan["current"]) for plan in plans][:2] == [("free", False), ("pro", True)]
        portal = await client.post("/api/v1/billing/portal", headers=_auth("eve"))
        assert _code(portal) == (403, "billing_portal_buyer_only")
        assert (await client.post("/api/v1/billing/cancel", headers=_auth("eve"))).status_code == 204
        row.cancel_at_period_end = True
        assert (await client.post("/api/v1/billing/resume", headers=_auth("eve"))).status_code == 204
        world.config = settings(billing_enabled=False)
        off = await client.get("/api/v1/billing/status", headers=_auth("eve"))
        assert off.json() == {"billing_enabled": False, "standing": None}
    assert world.provider.cancels == [{"subscription_id": "sub_garden_1", "immediately": False}]
    assert world.provider.resumes == [{"subscription_id": "sub_garden_1"}]


async def test_a_router_included_the_ordinary_way_is_the_same_router(world: World) -> None:
    app = FastAPI()
    app.include_router(billing_router(replace(world.deps(), demo_guard=None)), prefix="/api/v1")
    world.store.put(2)
    async with _client(app) as client:
        answer = await client.get("/api/v1/billing/overview", headers=_auth("demo"))
    assert answer.status_code == 200 and answer.json()["plan"] == "pro"
    paths = app.openapi()["paths"]
    names = {operation["operationId"].split("_api_v1_")[0] for path in paths.values() for operation in path.values()}
    assert names == {
        "billing_status",
        "billing_overview",
        "billing_plans",
        "billing_checkout",
        "billing_plan_preview",
        "billing_plan_switch",
        "billing_portal",
    }
    assert paths["/api/v1/billing/overview"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/BillingOverview"
    }


# ── /webhooks/{provider} ────────────────────────────────────────────────────


def _signed(step: Any, *, payer_ref: str = "user:1", **fields: Any) -> tuple[bytes, dict[str, str]]:
    event = paddle_event(
        step,
        payer_ref=payer_ref,
        price_id=fields.pop("price_id", "pri_team_chf_year"),
        app=fields.pop("app", "garden"),
        at=NOW,
        **fields,
    )
    raw = json.dumps(event).encode()
    return raw, sign_paddle(raw, SECRET)


async def test_the_webhook_is_not_there_while_off_or_for_another_provider(world: World) -> None:
    world.config = settings(billing_enabled=False)
    async with _app(billing_webhook_router(world.deps())) as client:
        assert _code(await client.post("/api/v1/webhooks/paddle", content=b"{}")) == (404, "billing_disabled")
        world.config = settings()
        assert _code(await client.post("/api/v1/webhooks/stripe", content=b"{}")) == (404, "billing_disabled")


async def test_an_event_is_recorded_and_applied_in_one_transaction(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    row = world.store.put(1, status="trialing", source="trial")
    async with _app(billing_webhook_router(world.deps())) as client:
        raw, headers = _signed("checkout", event_id="evt_one")
        answer = await client.post("/api/v1/webhooks/paddle", content=raw, headers=headers)
        assert (answer.status_code, answer.content) == (200, b"")
        assert (row.status, row.plan_code, world.events.commits) == ("active", "team", 1)
        assert world.events.events[("paddle", "evt_one")]["processed_at"] is not None
        again = await client.post("/api/v1/webhooks/paddle", content=raw, headers=headers)
        assert again.status_code == 200 and len(world.events.events) == 1
        other_app, other_headers = _signed("renewal", app="kitchen", event_id="evt_kitchen")
        assert (
            await client.post("/api/v1/webhooks/paddle", content=other_app, headers=other_headers)
        ).status_code == 200
        assert ("paddle", "evt_kitchen") not in world.events.events
        with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.billing"):
            forged = await client.post(
                "/api/v1/webhooks/paddle", content=raw, headers={"Paddle-Signature": "ts=1;h1=0"}
            )
            assert forged.status_code == 400
            unknown, unknown_headers = _signed("renewal", price_id="pri_unknown", event_id="evt_unknown")
            retried = await client.post("/api/v1/webhooks/paddle", content=unknown, headers=unknown_headers)
            assert retried.status_code == 503 and ("paddle", "evt_unknown") not in world.events.events
            nobody, nobody_headers = _signed(
                "renewal", payer_ref="user:404", event_id="evt_nobody", subscription_id="sub_none"
            )
            assert (
                await client.post("/api/v1/webhooks/paddle", content=nobody, headers=nobody_headers)
            ).status_code == 200
            poison = b'{"event_type": "subscription.updated"'
            assert (
                await client.post("/api/v1/webhooks/paddle", content=poison, headers=sign_paddle(poison, SECRET))
            ).status_code == 200
    lines = [record.getMessage() for record in caplog.records]
    assert any("answered 400: BillingError" in line for line in lines)
    assert any("answered 503: BillingError" in line for line in lines)
    assert any("answered 200: no_payer" in line for line in lines)
    assert any("answered 200: PoisonEventError" in line for line in lines)
    assert world.events.rollbacks == 3


async def test_a_transient_failure_rolls_back_and_names_only_its_type(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken(MemorySubscriptionStore):
        async def write(self, row: MemorySubscription, changes: Mapping[str, object]) -> None:
            raise RuntimeError("the database is down: buyer@example.com")

    world.store = Broken()
    world.store.put(1)
    async with _app(billing_webhook_router(world.deps())) as client:
        raw, headers = _signed("checkout", event_id="evt_down")
        with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.billing"):
            answer = await client.post("/api/v1/webhooks/paddle", content=raw, headers=headers)
    assert answer.status_code == 500 and world.events.events == {}
    assert "answered 500: RuntimeError" in caplog.text and "example.com" not in caplog.text


def test_the_webhook_router_needs_its_event_store(world: World) -> None:
    with pytest.raises(ValueError, match=r"deps\.events"):
        billing_webhook_router(replace(world.deps(), events=None))


# ── the operator ─────────────────────────────────────────────────────────────


class AppPlanChange(PlanChangeResponse):
    user_id: int


async def test_the_operator_lists_every_plan_whatever_the_switch(world: World) -> None:
    world.config = settings(billing_enabled=False)
    async with _app(billing_admin_router(world.deps())) as client:
        assert (await client.get("/api/v1/admin/plans", headers=_auth("ada"))).status_code == 403
        answer = await client.get("/api/v1/admin/plans", headers=_auth("root"))
    assert [plan["code"] for plan in answer.json()] == ["free", "pro", "team", "legacy"]
    assert answer.json()[0] == {"code": "free", "limits": {"beds": 1}, "sort": 0}


async def test_the_operator_grants_a_plan_with_the_apps_trail_and_answer(world: World) -> None:
    world.store.put(1, plan_code="free", status="trialing", source="trial", trial_ends_at=NOW)
    world.usage[1] = 12
    deps = world.deps(plan_change_model=AppPlanChange)
    async with _app(billing_admin_router(deps)) as client:
        unconfirmed = await client.post("/api/v1/admin/users/1/plan", json={"plan": "pro"}, headers=_auth("root"))
        assert _code(unconfirmed) == (409, "confirmation_required")
        unknown = await client.post(
            "/api/v1/admin/users/1/plan", json={"plan": "platinum", "acknowledged": True}, headers=_auth("root")
        )
        assert _code(unknown) == (422, "billing_plan_not_sold")
        missing = await client.post(
            "/api/v1/admin/users/404/plan", json={"plan": "pro", "acknowledged": True}, headers=_auth("root")
        )
        assert missing.status_code == 404
        answer = await client.post(
            "/api/v1/admin/users/1/plan", json={"plan": "PRO", "acknowledged": True}, headers=_auth("root")
        )
    assert answer.json() == {
        "previous_plan": "free",
        "plan": "pro",
        "limits": {"beds": 10},
        "over_limit": True,
        "usage": {"beds": 12},
        "kept_beta": False,
        "comped_until": None,
        "user_id": 1,
    }
    ((admin, target, grant),) = world.trail
    assert (admin.id, target.payer_id, grant.detail()["from"], grant.changed) == (9, 1, "free", True)


async def test_an_app_without_a_trail_still_grants(world: World) -> None:
    async with _app(billing_admin_router(replace(world.deps(), hooks=no_billing_hooks))) as client:
        answer = await client.post(
            "/api/v1/admin/users/5/plan", json={"plan": "team", "acknowledged": True}, headers=_auth("root")
        )
    assert answer.json()["previous_plan"] is None and "user_id" not in answer.json()
    assert world.trail == [] and world.store.rows[5].plan_code == "team"


async def test_without_a_target_the_operator_only_lists_plans(world: World) -> None:
    deps = replace(world.deps(), plan_target=None)
    async with _app(billing_admin_router(deps)) as client:
        answer = await client.post(
            "/api/v1/admin/users/1/plan", json={"plan": "pro", "acknowledged": True}, headers=_auth("root")
        )
    assert answer.status_code in (404, 405)


def test_the_operators_router_needs_its_guard(world: World) -> None:
    with pytest.raises(ValueError, match=r"deps\.admin"):
        billing_admin_router(replace(world.deps(), admin=None))
