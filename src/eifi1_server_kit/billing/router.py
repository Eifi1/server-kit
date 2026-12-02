"""Billing's routes as router factories: ``billing_router(BillingDeps(...))``, the provider's
``billing_webhook_router`` and the operator's ``billing_admin_router`` — the paths, bodies,
answers and refusal codes keksdose, Kurvenschmiede and kastlan answer today
(``docs/billing-harmonization.md`` §4–§6, §14 and §16 in ``Eifi1/ui-kit``).

Behind the ``fastapi`` extra. Each factory returns a
:class:`~eifi1_server_kit.app_routes.DeferredRouter`, built once when mounted::

    deps = BillingDeps(
        settings=get_settings, viewer=get_current_user, payer=billing_payer,
        subscriptions=subscription_store, events=billing_event_store,
        client=lambda: billing_service.provider_client(), catalogue=PLANS,
        demo_guard=not_in_the_demo, admin=current_admin, plan_target=plan_target,
    )
    mount(app, billing_router(deps), prefix="/api/v1")           # /billing/…
    mount(app, billing_webhook_router(deps), prefix="/api/v1")   # /webhooks/{provider}
    mount(app, billing_admin_router(deps), prefix="/api/v1")     # /admin/plans, /admin/users/{user_id}/plan
    install_contract_error_handlers(app)

**``/billing``** (:func:`billing_router`): ``GET /status`` answers everyone signed in
(``viewer``), billing on or off, a demo too (§12.19). Every other route is the payer's, in
this order of refusals: the app's ``demo_guard("billing")`` (403 ``demo_refused``), the
app's ``payer`` dependency (its own 401/403/404 for whoever is no payer), the switch (404
``billing_disabled``, before the body is read — kastlan's sweep sends none), the body (422),
then the service's (:mod:`~eifi1_server_kit.billing.service`). ``GET /overview``,
``GET /plans``, ``POST /checkout``, ``POST /plan/preview``, ``POST /plan``,
``POST /portal``; with ``in_app_cancel`` (kastlan) ``POST /cancel`` and ``POST /resume``,
both 204.

**``/webhooks/{provider}``** (:func:`billing_webhook_router`): 404 ``billing_disabled``
while off or for any provider but the deployment's; then the signature (400, with the
deployment's tolerance), the app's tag, the event store and the row, in one transaction,
answered by layer 1's :func:`~eifi1_server_kit.billing.webhook_answer` — an empty body with
its status, a log line naming the case and never the body.

**The operator** (:func:`billing_admin_router`): ``GET /plans`` (§14.12) behind the app's
``admin`` dependency, whatever the switch; with ``plan_target``, ``POST
/users/{user_id}/plan`` (``plan_path``) — the confirmation (409
``confirmation_required``), the grant, the app's trail, and
:class:`~eifi1_server_kit.billing.PlanChangeResponse` (``plan_change_model``).

The endpoints carry the apps' names (``billing_status``, ``billing_overview``,
``billing_plans``, ``billing_checkout``, ``billing_plan_preview``, ``billing_plan_switch``,
``billing_portal``, ``billing_cancel``, ``billing_resume``, ``billing_webhook``,
``list_plans``, ``change_plan``), so the operation ids stay. The routers raise no
``HTTPException``: every refusal is a coded kit refusal, answered by
:func:`~eifi1_server_kit.errors.install_contract_error_handlers`.

No ``from __future__ import annotations`` here, on purpose: the endpoints' parameter types
are closed over in the factories.
"""

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from eifi1_server_kit.billing.errors import BillingError, BillingErrorCode
from eifi1_server_kit.billing.events import PoisonEventError, parse_webhook_event
from eifi1_server_kit.billing.plans import BillingCurrency, PlanSpec
from eifi1_server_kit.billing.ports import BillingHooks, BillingPayer, PlanTarget
from eifi1_server_kit.billing.provider import BillingProviderClient
from eifi1_server_kit.billing.schemas import (
    AdminPlan,
    BillingOverview,
    BillingStatus,
    BillingStatusWithStanding,
    CheckoutAnswer,
    CheckoutRequest,
    PayerPlanOut,
    PlanChangeRequest,
    PlanChangeResponse,
    PlanOut,
    PlanSwitchPreview,
    PlanSwitchRequest,
    PortalRequest,
    admin_plans_out,
)
from eifi1_server_kit.billing.service import BillingService
from eifi1_server_kit.billing.settings import BillingSettings
from eifi1_server_kit.billing.webhooks import DispatchOutcome, webhook_answer
from eifi1_server_kit.clock import Clock, utc_now
from eifi1_server_kit.user_admin.actions import AdminAction, confirmation_level
from eifi1_server_kit.user_admin.rules import require_confirmation

try:
    from fastapi import Depends, Request, Response, status

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.billing.router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["BillingDeps", "billing_admin_router", "billing_router", "billing_webhook_router", "no_billing_hooks"]

logger = logging.getLogger("eifi1_server_kit.billing")


async def no_billing_hooks() -> BillingHooks:
    """``BillingDeps.hooks``' default: no usage, no currency, no buyer's name, no trail."""
    return BillingHooks()


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class BillingDeps:
    """What an app hands the billing routers: its dependencies, its catalogue and its choices.

    The dependencies are FastAPI dependencies of the app's own (a user, a session):

    * ``viewer`` — ``GET /billing/status``'s: whoever is signed in (kastlan: staff).
    * ``payer`` — every other ``/billing`` route's: answers a
      :class:`~eifi1_server_kit.billing.ports.BillingPayer` and refuses whoever is no payer
      itself (Kurvenschmiede's reviewer, kastlan's non-admin).
    * ``subscriptions`` — a :class:`~eifi1_server_kit.billing.ports.SubscriptionStore` on the
      request's session (``SqlSubscriptionStore`` on ``[sql]``).
    * ``hooks`` — the request's :class:`~eifi1_server_kit.billing.ports.BillingHooks`.
    * ``demo_guard`` — the app's factory, ``demo_guard("billing")``, first on every route but
      the status; ``None``: no demo.
    * ``standing`` — kastlan's: a dependency answering the status's payer
      (``BillingPayer | None``, ``None`` for a demo); with it ``GET /billing/status``
      answers :class:`~eifi1_server_kit.billing.BillingStatusWithStanding`.
    * ``events`` and ``webhook_subscriptions`` — the webhook's stores, on ONE session
      (kastlan's system session, §12.20): a
      :class:`~eifi1_server_kit.billing.ports.BillingEventStore`, and the subscription
      store on the same session (default: ``subscriptions``, which FastAPI then resolves on
      the same request's session).
    * ``admin`` — the operator's guard on :func:`billing_admin_router`, answering the admin;
      ``plan_target`` — a dependency on the path's id (``user_id``) answering a
      :class:`~eifi1_server_kit.billing.ports.PlanTarget`; it mounts the plan change.

    ``client`` is the app's module-level seam (§14.8), CALLED per provider request — pass
    ``lambda: billing_service.provider_client()``, so the tests' replacement reaches it.
    ``settings`` is called per request (``get_settings``; kastlan ``lambda: settings``).
    """

    settings: Callable[[], BillingSettings]
    viewer: Callable[..., Any]
    payer: Callable[..., Any]
    subscriptions: Callable[..., Any]
    client: Callable[[], BillingProviderClient]
    catalogue: Mapping[str, PlanSpec]
    hooks: Callable[..., Any] = no_billing_hooks
    demo_guard: Callable[[str], Callable[..., Any]] | None = None
    #: The plans on sale (keksdose's ``SOLD``); ``None``: every plan of the catalogue.
    sold: Collection[str] | None = None
    #: The checkout's payer reference: ``"user"`` → ``"user:42"``; kastlan ``"company"``.
    payer_prefix: str = "user"
    #: kastlan's buyer (§15.2.11): the checkout names the person, the webhook stores them.
    record_buyer: bool = False
    #: The overview's currency where neither the subscription nor the ``currency`` hook names one.
    default_currency: BillingCurrency = BillingCurrency.CHF
    #: kastlan's ``POST /billing/cancel`` and ``POST /billing/resume`` (§16).
    in_app_cancel: bool = False
    standing: Callable[..., Any] | None = None
    #: kastlan's ``GET /billing/plans``: each plan with ``current`` (:class:`~eifi1_server_kit.billing.PayerPlanOut`).
    mark_current_plan: bool = False
    events: Callable[..., Any] | None = None
    webhook_subscriptions: Callable[..., Any] | None = None
    admin: Callable[..., Any] | None = None
    plan_target: Callable[..., Any] | None = None
    #: The plan change's path under the admin router: keksdose's and Kurvenschmiede's; kastlan
    #: ``"/companies/{company_id}/plan"`` (its ``plan_target`` reads ``company_id``).
    plan_path: str = "/users/{user_id}/plan"
    #: The plan change's answer: a subclass adds the app's fields (keksdose's ``user_id``),
    #: filled from :attr:`~eifi1_server_kit.billing.ports.PlanTarget.answer`.
    plan_change_model: type[PlanChangeResponse] = PlanChangeResponse
    now: Clock = utc_now


def _service(deps: BillingDeps, *, subscriptions: Callable[..., Any] | None = None) -> Callable[..., Any]:
    async def service(
        store: Annotated[Any, Depends(subscriptions or deps.subscriptions)],
        hooks: Annotated[BillingHooks, Depends(deps.hooks)],
    ) -> BillingService[Any]:
        return _build(deps, store, hooks)

    return service


def _build(deps: BillingDeps, store: Any, hooks: BillingHooks | None) -> BillingService[Any]:
    return BillingService(
        settings=deps.settings(),
        subscriptions=store,
        client=deps.client,
        catalogue=deps.catalogue,
        sold=deps.sold,
        hooks=hooks,
        payer_prefix=deps.payer_prefix,
        record_buyer=deps.record_buyer,
        default_currency=deps.default_currency,
        now=deps.now,
    )


def _billing_payer(deps: BillingDeps) -> Callable[..., Any]:
    async def payer(found: Annotated[BillingPayer, Depends(deps.payer)]) -> BillingPayer:
        deps.settings().require_billing_enabled()
        return found

    return payer


def _plain_status(router: DeferredRouter, deps: BillingDeps) -> None:
    @router.get("/status", response_model=BillingStatus)
    async def billing_status(_viewer: Annotated[Any, Depends(deps.viewer)]) -> BillingStatus:
        """Whether billing exists (§4): the one billing route that answers while it is off,
        and to a demo (§12.19)."""
        return BillingStatus(billing_enabled=deps.settings().billing_enabled)


def _status_with_standing(router: DeferredRouter, deps: BillingDeps, standing: Callable[..., Any]) -> None:
    @router.get("/status", response_model=BillingStatusWithStanding)
    async def billing_status(
        _viewer: Annotated[Any, Depends(deps.viewer)],
        payer: Annotated[BillingPayer | None, Depends(standing)],
        service: Annotated[BillingService[Any], Depends(_service(deps))],
    ) -> BillingStatusWithStanding:
        """Whether billing exists, and the payer's standing for every member's write lock
        and banners (§3.3, §16.7 A): ``null`` while off, for a demo and without a row."""
        found = None if payer is None else await service.standing(payer)
        return BillingStatusWithStanding(billing_enabled=deps.settings().billing_enabled, standing=found)


def _plans_on_sale(router: DeferredRouter, deps: BillingDeps, guards: list[Any]) -> None:
    @router.get("/plans", response_model=list[PlanOut], dependencies=guards)
    async def billing_plans(
        _payer: Annotated[BillingPayer, Depends(_billing_payer(deps))],
        service: Annotated[BillingService[Any], Depends(_service(deps))],
    ) -> list[PlanOut]:
        """The plans on sale, cheapest first, with every price they are sold at (§4) —
        prices nested currency → interval → gross minor units. The names and feature lines
        are the page's own words."""
        return service.plans()


def _plans_marking_current(router: DeferredRouter, deps: BillingDeps, guards: list[Any]) -> None:
    @router.get("/plans", response_model=list[PayerPlanOut], dependencies=guards)
    async def billing_plans(
        payer: Annotated[BillingPayer, Depends(_billing_payer(deps))],
        service: Annotated[BillingService[Any], Depends(_service(deps))],
    ) -> list[PayerPlanOut]:
        """The plans on sale, cheapest first, every price, each marked ``current`` when it is
        the payer's (§4)."""
        return await service.payer_plans(payer)


def billing_router(
    deps: BillingDeps, *, prefix: str = "/billing", tags: Sequence[str] = ("billing",)
) -> DeferredRouter:
    """The payer's billing routes (see the module docstring), on
    ``DeferredRouter(prefix=prefix, tags=tags)``."""
    Service = Annotated[BillingService[Any], Depends(_service(deps))]  # noqa: N806
    Payer = Annotated[BillingPayer, Depends(_billing_payer(deps))]  # noqa: N806
    guards = [] if deps.demo_guard is None else [Depends(deps.demo_guard("billing"))]
    router = DeferredRouter(prefix=prefix, tags=list(tags))

    if deps.standing is None:
        _plain_status(router, deps)
    else:
        _status_with_standing(router, deps, deps.standing)

    @router.get("/overview", response_model=BillingOverview, dependencies=guards)
    async def billing_overview(payer: Payer, service: Service) -> BillingOverview:
        """The payer's own subscription: plan, status, standing, dates, limits, usage, currency,
        and the provider's state (§4, §14.5, §15.2.10, §16.3). Never anybody else's (§12.6)."""
        return await service.overview(payer)

    if deps.mark_current_plan:
        _plans_marking_current(router, deps, guards)
    else:
        _plans_on_sale(router, deps, guards)

    @router.post("/checkout", response_model=CheckoutAnswer, dependencies=guards)
    async def billing_checkout(payload: CheckoutRequest, payer: Payer, service: Service) -> CheckoutAnswer:
        """The provider's checkout for one plan, interval and currency (§4, §14.2): its URL.
        422 ``billing_plan_not_sold``; 409 ``billing_already_subscribed`` while a provider
        subscription runs (a plan change is ``POST /plan``, §14.6); 503
        ``billing_not_configured``; 502 ``billing_provider_unavailable``. The way back is
        configuration, never a field (§14.4)."""
        return await service.checkout(payer, payload)

    @router.post("/plan/preview", response_model=PlanSwitchPreview, dependencies=guards)
    async def billing_plan_preview(payload: PlanSwitchRequest, payer: Payer, service: Service) -> PlanSwitchPreview:
        """What switching the running subscription would charge or credit now, the next charge,
        and the dimensions over the new plan's limits (§15.2.10). Nothing changes. 409
        ``billing_not_subscribed`` (the page offers the checkout), 422
        ``billing_plan_not_sold``, 409 ``billing_plan_unchanged``."""
        return await service.preview_switch(payer, payload)

    @router.post("/plan", response_model=PlanSwitchPreview, dependencies=guards)
    async def billing_plan_switch(payload: PlanSwitchRequest, payer: Payer, service: Service) -> PlanSwitchPreview:
        """The switch, immediately and prorated (§15.2.10): a declined upgrade changes nothing.
        The row follows through the provider's ``subscription.updated``; the page polls."""
        return await service.switch(payer, payload)

    @router.post("/portal", response_model=CheckoutAnswer, dependencies=guards)
    async def billing_portal(payer: Payer, service: Service, payload: PortalRequest | None = None) -> CheckoutAnswer:
        """A fresh link to the provider's portal, never stored (§14.5): ``overview``, ``cancel``
        or ``payment_method``. 403 ``billing_portal_buyer_only`` where the row stores another
        buyer (§16.2); 409 ``billing_not_at_provider`` before the payer reached the provider."""
        return await service.portal(payer, payload)

    if deps.in_app_cancel:

        @router.post("/cancel", status_code=status.HTTP_204_NO_CONTENT, dependencies=guards)
        async def billing_cancel(payer: Payer, service: Service) -> Response:
            """Cancel at the period's end, in the app (§16.2): no portal session. The row follows
            through the provider's ``subscription.updated``."""
            await service.cancel(payer)
            return Response(status_code=status.HTTP_204_NO_CONTENT)

        @router.post("/resume", status_code=status.HTTP_204_NO_CONTENT, dependencies=guards)
        async def billing_resume(payer: Payer, service: Service) -> Response:
            """Keep the subscription: undo a cancellation at the period's end (§16.8)."""
            await service.resume(payer)
            return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router


def _log_line(result: object) -> str:
    """What a webhook's log line says of ``result``: the case and the kit's own message, which
    names a field or a code, never a value — and only the type of anything else, whose
    message might quote the body."""
    if isinstance(result, DispatchOutcome):
        return str(result)
    if isinstance(result, BillingError | PoisonEventError):
        return f"{type(result).__name__}: {result}"
    return type(result).__name__


def billing_webhook_router(
    deps: BillingDeps, *, prefix: str = "/webhooks", tags: Sequence[str] = ("billing",)
) -> DeferredRouter:
    """``POST /{provider}``, the provider's signed events (§5), on
    ``DeferredRouter(prefix=prefix, tags=tags)``. Needs ``deps.events``."""
    if deps.events is None:
        raise ValueError("billing_webhook_router needs deps.events, the webhook's event store")
    Events = Annotated[Any, Depends(deps.events)]  # noqa: N806
    Rows = Annotated[Any, Depends(deps.webhook_subscriptions or deps.subscriptions)]  # noqa: N806
    router = DeferredRouter(prefix=prefix, tags=list(tags))

    @router.post("/{provider}", status_code=status.HTTP_200_OK)
    async def billing_webhook(provider: str, request: Request, events: Events, rows: Rows) -> Response:
        """One signed event, recorded and applied in one transaction (§5, §14.3).

        404 ``billing_disabled`` while billing is off, or for a provider that isn't the
        deployment's (only its own has a secret to check). Then server-kit's policy: 400 for
        a bad or stale signature, 200 for everything decided — applied, a duplicate, an
        event billing doesn't use, another app's or an untagged one, a poison event — 503
        for a price the settings don't know and 500 for anything transient, both retried by
        the provider. The body is never logged: it carries the buyer's details."""
        settings = deps.settings()
        settings.require_billing_enabled()
        if settings.billing_provider is None or provider != settings.billing_provider:
            raise BillingError(BillingErrorCode.BILLING_DISABLED)
        raw = await request.body()
        result: DispatchOutcome | BaseException | None
        try:
            settings.verify_billing_webhook(settings.billing_provider, raw, request.headers)
            event = parse_webhook_event(settings.billing_provider, raw, app=settings.billing_app)
            result = None if event is None else await _build(deps, rows, None).receive(event, events)
            await events.commit()
        except Exception as exc:  # the answer policy decides, below
            await events.rollback()
            result = exc
        answer = webhook_answer(result)
        if answer.log:
            logger.warning("billing webhook %s answered %s: %s", provider, answer.status_code, _log_line(result))
        return Response(status_code=answer.status_code)

    return router


def billing_admin_router(
    deps: BillingDeps, *, prefix: str = "/admin", tags: Sequence[str] = ("admin",)
) -> DeferredRouter:
    """The operator's plans (§6, §14.12), every route behind ``deps.admin``, on
    ``DeferredRouter(prefix=prefix, tags=tags)``: ``GET /plans``, and with
    ``deps.plan_target`` the plan change at ``deps.plan_path``. Whatever the billing switch
    says: an operator grants plans with billing off too."""
    if deps.admin is None:
        raise ValueError("billing_admin_router needs deps.admin, the operator's guard")
    Admin = Annotated[Any, Depends(deps.admin)]  # noqa: N806
    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(deps.admin)])

    @router.get("/plans", response_model=list[AdminPlan])
    async def list_plans() -> list[AdminPlan]:
        """Every plan an operator can grant: the catalogue's codes, limits and order, the plans
        not sold any more included — the accounts on them keep them. No prices: those are the
        payer's ``GET /billing/plans``."""
        return admin_plans_out(deps.catalogue)

    if deps.plan_target is not None:
        Service = Annotated[BillingService[Any], Depends(_service(deps))]  # noqa: N806
        Hooks = Annotated[BillingHooks, Depends(deps.hooks)]  # noqa: N806
        Target = Annotated[PlanTarget, Depends(deps.plan_target)]  # noqa: N806
        model = deps.plan_change_model

        @router.post(deps.plan_path, response_model=model)
        async def change_plan(
            payload: PlanChangeRequest, admin: Admin, target: Target, service: Service, hooks: Hooks
        ) -> PlanChangeResponse:
            """An operator's plan or grant (§6): ``comped`` by hand, until ``comped_until`` or
            without an end, at the ``acknowledge`` level (409 ``confirmation_required``) — a
            running beta given no end keeps its beta and moves its plan only (§12.34). A plan
            the catalogue doesn't hold: 422 ``billing_plan_not_sold``. Nothing is deleted or
            locked on a downgrade: the answer says what is over the new limits (§3.4)."""
            require_confirmation(
                confirmation_level(AdminAction.PLAN),
                target_email=target.email,
                acknowledged=payload.acknowledged,
                confirm_email=None,
            )
            grant = await service.grant_plan(target.payer_id, payload.plan, comped_until=payload.comped_until)
            if hooks.plan_changed is not None:
                await hooks.plan_changed(admin, target, grant)
            answer = PlanChangeResponse.of(
                grant.previous_plan, grant.plan, grant.usage, kept_beta=grant.kept_beta, comped_until=grant.comped_until
            )
            return model.model_validate({**answer.model_dump(), **target.answer})

    return router
