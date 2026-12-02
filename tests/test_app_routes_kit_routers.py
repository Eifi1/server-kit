"""The kit's own routers are deferred (0.34): every router factory makes a
:class:`~eifi1_server_kit.app_routes.DeferredRouter`, so an app that mounts it builds each of its
routes once, and an app that includes it gets the router it always got.

For every factory, the app is built from the router it makes in each way an app takes one —
included into the app (Staunlabor), included into the app's own ``APIRouter`` first (kastlan's
feedback and translation routers), included into the app's own ``DeferredRouter`` that the app
then mounts (keksdose's inbox), and mounted under :func:`shared_dependency_analysis` — and
compared, route for route and in the OpenAPI schema, with the app the same factory made before
0.34: a plain ``APIRouter`` (the module's ``DeferredRouter`` swapped back for one), included.
The comparison is ``tests/test_app_routes.py``'s.

The deps are the router tests' own, configured so each factory adds every route it can (the
passkeys and two-factor, the operator's erasure, public feedback with replies).
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from fastapi import APIRouter, FastAPI

import eifi1_server_kit
import eifi1_server_kit.assistant.router as assistant_module
import eifi1_server_kit.auth.jobs as auth_jobs_module
import eifi1_server_kit.auth.router as auth_router_module
import eifi1_server_kit.billing.router as billing_module
import eifi1_server_kit.demo.router as demo_module
import eifi1_server_kit.dev_switch.router as dev_switch_module
import eifi1_server_kit.feedback.router as feedback_module
import eifi1_server_kit.jobs.router as jobs_module
import eifi1_server_kit.legal.router as legal_module
import eifi1_server_kit.notifications.router as notifications_module
import eifi1_server_kit.notifications.settings_router as notification_settings_module
import eifi1_server_kit.teams.router as teams_module
import eifi1_server_kit.tours.router as tours_module
import eifi1_server_kit.translation_review.router as translation_review_module
import eifi1_server_kit.user_admin.router as user_admin_module
import eifi1_server_kit.version.router as version_module
from eifi1_server_kit.app_routes import DeferredRouter, mount, shared_dependency_analysis
from eifi1_server_kit.auth.jobs import AccountJobsDeps
from eifi1_server_kit.auth.schemas import TokenResponse
from eifi1_server_kit.auth.sql import AccountPrune
from eifi1_server_kit.demo.router import DemoSessionDeps
from eifi1_server_kit.dev_switch.router import DevSwitchDeps
from eifi1_server_kit.errors import install_contract_error_handlers
from eifi1_server_kit.jobs import require_jobs_token
from eifi1_server_kit.legal.router import LegalAdminDeps
from eifi1_server_kit.notifications import QueueService
from eifi1_server_kit.notifications.router import InboxDeps
from eifi1_server_kit.notifications.settings_router import NotificationSettingsDeps
from eifi1_server_kit.notifications.testing import InMemoryInboxStore, InMemoryNotificationQueue, RecordingFlushPort
from eifi1_server_kit.tours.router import TourProgressDeps
from eifi1_server_kit.user_admin import DeletionMode
from eifi1_server_kit.user_admin.service import ErasureRun
from tests.assistant.test_router import KEKSDOSE_WIRE, deps_for
from tests.assistant.test_router import World as AssistantWorld
from tests.auth._world import POLICY, World
from tests.billing.test_layer2_router import World as BillingWorld
from tests.demo.test_router import DemoResponse, FakeDemoAccounts
from tests.demo.test_router import _ip as demo_ip
from tests.feedback.test_router_public import World as FeedbackWorld
from tests.legal._world import Mailer, legal_for
from tests.legal.test_router import legal_store, require_admin
from tests.notifications import test_settings_router as switches
from tests.notifications.test_router import current_user_id as inbox_user
from tests.notifications.test_router import refuse_closed
from tests.teams._teams_world import TeamsWorld
from tests.test_app_routes import _describe
from tests.test_dev_switch_router import ROLES, not_a_demo, switcher
from tests.test_jobs_registry import TOKEN as JOBS_TOKEN
from tests.test_jobs_registry import registry as jobs_registry
from tests.tours.test_router import NOW, SpyStore, refuse_demo
from tests.tours.test_router import current_user_id as tours_user
from tests.translation_review.test_router import World as ReviewWorld
from tests.user_admin._admin_world import AdminWorld

PREFIX = "/api/v1"
SRC = Path(eifi1_server_kit.__file__).parent


# --- every factory, with the deps its own tests use ------------------------------------------


async def _prune(before: datetime) -> AccountPrune:
    return AccountPrune(sessions=0, challenges=0, links=0, invitations=0)


async def _erase_due() -> ErasureRun:
    return ErasureRun(erased=(), skipped=(), failed=())


async def _sweep_uploads(before: datetime) -> int:
    return 0


def _auth(make: Callable[..., APIRouter]) -> Callable[[], APIRouter]:
    deps = World(two_factor=True).deps
    return lambda: make(deps)


def _user_admin() -> Callable[[], APIRouter]:
    world = AdminWorld(
        policy=dataclasses.replace(POLICY, deletion_mode=DeletionMode.OPERATOR), mail_backend="console", two_factor=True
    )
    return lambda: user_admin_module.user_admin_router(world.admin_deps)


def _teams(make: Callable[..., APIRouter]) -> Callable[[], APIRouter]:
    deps = TeamsWorld().teams_deps
    return lambda: make(deps)


def _account_jobs() -> Callable[[], APIRouter]:
    deps = AccountJobsDeps(
        token=lambda: "s3cret", prune=_prune, erase_due=_erase_due, sweep_uploads=_sweep_uploads, now=lambda: NOW
    )
    return lambda: auth_jobs_module.account_jobs_router(deps)


def _feedback() -> Callable[[], APIRouter]:
    deps = FeedbackWorld().deps
    return lambda: feedback_module.feedback_router(deps)


def _translation_review() -> Callable[[], APIRouter]:
    deps = ReviewWorld().deps
    return lambda: translation_review_module.translation_review_router(deps)


def _inbox() -> Callable[[], APIRouter]:
    store = InMemoryInboxStore(NOW)
    deps = InboxDeps(store=lambda: store, current_user_id=inbox_user, guards=(refuse_closed,))
    return lambda: notifications_module.inbox_router(deps)


def _notifications_jobs() -> Callable[[], APIRouter]:
    service = QueueService(InMemoryNotificationQueue(), RecordingFlushPort(), app_base_url="https://app.example")
    token = require_jobs_token(lambda: "s3cret")
    return lambda: notifications_module.notifications_jobs_router(lambda: service, token, now=lambda: NOW)


def _tours() -> Callable[[], APIRouter]:
    store = SpyStore({})
    deps = TourProgressDeps(store=lambda: store, current_user_id=tours_user, guards=(refuse_demo,), now=lambda: NOW)
    return lambda: tours_module.tour_progress_router(deps)


def _dev_switch() -> Callable[[], APIRouter]:
    deps = DevSwitchDeps(
        gate=lambda: True, switcher=switcher, roles=ROLES, plans=("free", "pro"), clock=True, guards=(not_a_demo,)
    )
    return lambda: dev_switch_module.dev_switch_router(deps)


def _notification_settings() -> Callable[[], APIRouter]:
    """keksdose's shape, every option on: the knobs beside the switches, a store of its own for
    the unsubscribe, guards on both pairs of routes."""
    world = switches.World()
    deps = NotificationSettingsDeps(
        store=lambda: world.store,
        current_user_id=switches.current_user_id,
        types=switches.account_types,
        body=switches.KnobsPatch,
        response=switches.KnobsResponse,
        knobs=lambda: world.knobs,
        secret=lambda: switches.SECRET,
        unsubscribe_store=lambda: world.unsubscribe_store,
        guards=(switches.refuse_demo,),
        unsubscribe_guards=(switches.refuse_demo,),
    )
    return lambda: notification_settings_module.notification_settings_router(deps)


def _legal() -> Callable[[], APIRouter]:
    legal = legal_for(Mailer())
    return lambda: legal_module.legal_router(legal)


def _legal_admin() -> Callable[[], APIRouter]:
    deps = LegalAdminDeps(legal=legal_for(Mailer()), store=legal_store, guards=(require_admin,))
    return lambda: legal_module.legal_admin_router(deps)


def _demo_session() -> Callable[[], APIRouter]:
    accounts = FakeDemoAccounts(World())
    deps = DemoSessionDeps(
        accounts=lambda: accounts,
        locale=lambda locale: locale or "de-CH",
        client_address=demo_ip,
        token_model=TokenResponse[DemoResponse],
        me_model=DemoResponse,
        now=lambda: NOW,
    )
    return lambda: demo_module.demo_session_router(deps)


def _jobs() -> Callable[[], APIRouter]:
    registry = jobs_registry()
    guard = require_jobs_token(lambda: JOBS_TOKEN)
    return lambda: jobs_module.jobs_router(registry, guards=(guard,))


def _billing(make: Callable[..., APIRouter]) -> Callable[[], APIRouter]:
    """kastlan's shape, every route on: the status with its standing, the plans marking the
    current one, the cancel and the resume; the webhook's store, the operator's plan change."""
    deps = BillingWorld().deps(company=True, in_app_cancel=True, mark_current_plan=True)
    return lambda: make(deps)


def _assistant() -> Callable[[], APIRouter]:
    """keksdose's shape, every option on: guards on every route, the billing gate on the ask, the
    app's toolkit and status fields, its narrowed wire models."""
    world = AssistantWorld()
    world.wire = KEKSDOSE_WIRE
    deps = deps_for(world)
    return lambda: assistant_module.assistant_router(deps)


#: Each factory: the module whose ``DeferredRouter`` it makes, and what makes its router
#: (deps built once, so every router a test makes stands on the same callables and models).
FACTORIES: dict[str, tuple[ModuleType, Callable[[], Callable[[], APIRouter]]]] = {
    "auth.router.auth_router": (auth_router_module, lambda: _auth(auth_router_module.auth_router)),
    "auth.router.invitations_admin_router": (
        auth_router_module,
        lambda: _auth(auth_router_module.invitations_admin_router),
    ),
    "auth.jobs.account_jobs_router": (auth_jobs_module, _account_jobs),
    "user_admin.router.user_admin_router": (user_admin_module, _user_admin),
    "teams.router.teams_router": (teams_module, lambda: _teams(teams_module.teams_router)),
    "teams.router.teams_admin_router": (teams_module, lambda: _teams(teams_module.teams_admin_router)),
    "feedback.router.feedback_router": (feedback_module, _feedback),
    "translation_review.router.translation_review_router": (translation_review_module, _translation_review),
    "notifications.router.inbox_router": (notifications_module, _inbox),
    "notifications.router.notifications_jobs_router": (notifications_module, _notifications_jobs),
    "tours.router.tour_progress_router": (tours_module, _tours),
    "version.router.health_router": (version_module, lambda: lambda: version_module.health_router(version="0.34.0")),
    "version.router.version_router": (
        version_module,
        lambda: lambda: version_module.version_router(version="0.34.0", changelog=None),
    ),
    "dev_switch.router.dev_switch_router": (dev_switch_module, _dev_switch),
    # 0.34: round B's layer 2 and billing's.
    "notifications.settings_router.notification_settings_router": (
        notification_settings_module,
        _notification_settings,
    ),
    "legal.router.legal_router": (legal_module, _legal),
    "legal.router.legal_admin_router": (legal_module, _legal_admin),
    "demo.router.demo_session_router": (demo_module, _demo_session),
    "jobs.router.jobs_router": (jobs_module, _jobs),
    "billing.router.billing_router": (billing_module, lambda: _billing(billing_module.billing_router)),
    "billing.router.billing_webhook_router": (billing_module, lambda: _billing(billing_module.billing_webhook_router)),
    "billing.router.billing_admin_router": (billing_module, lambda: _billing(billing_module.billing_admin_router)),
    # 0.34: the help assistant.
    "assistant.router.assistant_router": (assistant_module, _assistant),
}


def _plain(module: ModuleType, make: Callable[[], APIRouter]) -> APIRouter:
    """The router the factory made before 0.34: a plain ``APIRouter``, its routes built by its
    decorators."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(module, "DeferredRouter", APIRouter)
        router = make()
    assert type(router) is APIRouter
    return router


# --- the ways an app takes a router ---------------------------------------------------------


def _included(app: FastAPI, router: APIRouter) -> None:
    app.include_router(router, prefix=PREFIX)


def _into_own_router(app: FastAPI, router: APIRouter) -> None:
    own = APIRouter()
    own.include_router(router)
    app.include_router(own, prefix=PREFIX)


def _into_own_deferred_router(app: FastAPI, router: APIRouter) -> None:
    own = DeferredRouter()
    own.include_router(router)
    with shared_dependency_analysis():
        mount(app, own, prefix=PREFIX)


def _mounted(app: FastAPI, router: APIRouter) -> None:
    with shared_dependency_analysis():
        mount(app, router, prefix=PREFIX)


WAYS: dict[str, Callable[[FastAPI, APIRouter], None]] = {
    "included": _included,
    "into_own_router": _into_own_router,
    "into_own_deferred_router": _into_own_deferred_router,
    "mounted": _mounted,
}


def _app(take: Callable[[FastAPI, APIRouter], None], router: APIRouter) -> FastAPI:
    app = FastAPI()
    install_contract_error_handlers(app)
    take(app, router)
    return app


# --- the tests -------------------------------------------------------------------------------


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("factory", FACTORIES)
def test_each_way_an_app_takes_a_kit_router_it_gets_the_app_it_got_before(factory: str, way: str) -> None:
    """Route for route — path, operation id, response class, dependencies down the whole
    tree — and the schema byte for byte, against the plain router included."""
    module, setup = FACTORIES[factory]
    make = setup()
    reference = _app(_included, _plain(module, make))
    router = make()
    assert isinstance(router, DeferredRouter)
    assert router.deferred
    built = _app(WAYS[way], router)
    # Mounted, its routes are built on the app alone; any other way reads them, as before.
    assert router.deferred is (way == "mounted")

    mine, theirs = _describe(built), _describe(reference)
    assert len(mine) == len(theirs) > 4  # FastAPI's four docs routes, and the router's
    for route, expected in zip(mine, theirs, strict=True):
        assert route == expected
    assert built.openapi() == reference.openapi()


@pytest.mark.parametrize("way", WAYS)
async def test_each_way_the_routes_answer(way: str) -> None:
    """Over HTTP, through the app's prefix: a public route, and one behind the app's guard and
    its sign-in."""
    app = _app(WAYS[way], version_module.health_router(version="0.34.0"))
    WAYS[way](app, _tours()())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(f"{PREFIX}/health")).json() == {"status": "ok", "version": "0.34.0"}
        assert (await client.get(f"{PREFIX}/tours/progress", headers={"x-user": "ada"})).json() == {"completed": {}}
        assert (await client.get(f"{PREFIX}/tours/progress", headers={"x-user": "demo"})).status_code == 403
        assert (await client.get(f"{PREFIX}/tours/progress")).status_code == 401


def _kit_routers() -> tuple[list[str], set[str]]:
    """Every ``APIRouter(...)`` a kit module makes, and the router factories: every public
    function of a module that answers an ``APIRouter`` (or a ``DeferredRouter``)."""
    plain: list[str] = []
    factories: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        module = ".".join(path.relative_to(SRC).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "APIRouter":
                plain.append(f"{module}:{node.lineno} makes a plain APIRouter")
        for node in tree.body:
            if (
                isinstance(node, ast.FunctionDef)
                and not node.name.startswith("_")
                and isinstance(node.returns, ast.Name)
                and node.returns.id in {"APIRouter", "DeferredRouter"}
            ):
                factories.add(f"{module}.{node.name}")
    return plain, factories


def test_no_kit_module_makes_a_plain_router_and_every_factory_is_compared_above() -> None:
    """A router factory added later is deferred too, and joins :data:`FACTORIES`."""
    plain, factories = _kit_routers()
    assert plain == []
    assert factories == set(FACTORIES)
