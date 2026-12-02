"""The notification settings and the one-click unsubscribe over HTTP (0.34): the four routes
keksdose, Kurvenschmiede and kastlan each wrote, on the fakes, mounted as an app mounts them —
with ``types`` alone (Kurvenschmiede, kastlan) and with knobs beside them (keksdose).

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI.
"""

import importlib
import sys
from collections.abc import AsyncIterator, Mapping
from typing import Annotated, Any

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import Field

from eifi1_server_kit.app_routes import DeferredRouter, mount
from eifi1_server_kit.auth.limits import Budget
from eifi1_server_kit.errors import install_contract_error_handlers
from eifi1_server_kit.notifications import (
    DigestFields,
    DigestUpdate,
    NotificationSettingsResponse,
    NotificationSettingsUpdate,
    NotificationType,
    NotificationTypes,
    QuietHoursFields,
    QuietHoursUpdate,
    StoredSwitches,
    unsubscribe_token,
)
from eifi1_server_kit.notifications.settings_router import (
    UNSUBSCRIBE_LIMIT,
    NotificationSettingsDeps,
    notification_settings_router,
)
from eifi1_server_kit.notifications.testing import InMemoryNotificationSwitchStore

SECRET = "the-unsubscribe-secret"
TYPES = NotificationTypes(
    NotificationType("feedback_answered", app=True, email=True),
    NotificationType("share_granted", app=False, email=False),
    NotificationType("feedback_received", app=True, email=True),
)
#: People by the header that signs them in; 9 is the demo, 7 the admin.
PEOPLE = {"ada": 1, "bo": 2, "admin": 7, "demo": 9}


class SettingsPatch(NotificationSettingsUpdate):
    registry = TYPES


class KnobsPatch(DigestUpdate, QuietHoursUpdate, NotificationSettingsUpdate):
    """keksdose's body: the switches, its quiet hours, its digest and a knob of its own."""

    registry = TYPES
    low_balance_threshold: float | None = Field(default=None, ge=0)


class KnobsResponse(DigestFields, QuietHoursFields, NotificationSettingsResponse):
    low_balance_threshold: float | None = None


class Knobs:
    """keksdose's settings row, in memory."""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, object]] = {}

    async def read(self, user_id: int) -> Mapping[str, object]:
        return dict(self.rows.get(user_id, {}))

    async def write(self, user_id: int, updates: Mapping[str, object]) -> None:
        self.rows.setdefault(user_id, {}).update(updates)


async def current_user_id(x_user: Annotated[str | None, Header()] = None) -> int:
    if x_user not in PEOPLE:
        raise HTTPException(401, "Not authenticated")
    return PEOPLE[x_user]


async def account_types(x_user: Annotated[str | None, Header()] = None) -> NotificationTypes:
    """The account's registry: the admin alert for an admin only."""
    return TYPES if x_user == "admin" else TYPES.receivable(lambda item: item.id != "feedback_received")


async def refuse_demo(x_user: Annotated[str | None, Header()] = None) -> None:
    """Kurvenschmiede's ``not_in_the_demo``, the GET included."""
    if x_user == "demo":
        raise HTTPException(403, {"code": "demo_refused"})


class World:
    def __init__(self) -> None:
        self.store = InMemoryNotificationSwitchStore(accounts={1, 2, 7, 9})
        self.unsubscribe_store = InMemoryNotificationSwitchStore(accounts={1, 2, 7, 9})
        self.knobs = Knobs()
        self.secret: object = SECRET
        self.public_calls = 0


def app_for(world: World, **options: Any) -> FastAPI:
    async def public_guard() -> None:
        world.public_calls += 1

    values: dict[str, Any] = {
        "store": lambda: world.store,
        "current_user_id": current_user_id,
        "types": account_types,
        "body": SettingsPatch,
        "secret": lambda: world.secret,
        "guards": (refuse_demo,),
        "unsubscribe_guards": (public_guard,),
    }
    values.update(options)
    router = notification_settings_router(NotificationSettingsDeps(**values))
    assert isinstance(router, DeferredRouter)
    app = FastAPI()
    mount(app, router, prefix="/api/v1")
    install_contract_error_handlers(app)
    return app


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
async def client(world: World) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_for(world)), base_url="http://test") as made:
        yield made


async def test_the_settings_list_each_receivable_type(client: httpx.AsyncClient) -> None:
    answer = await client.get("/api/v1/notifications/settings", headers={"X-User": "ada"})
    assert answer.status_code == 200
    assert answer.json() == {
        "types": {
            "feedback_answered": {"app": True, "email": True, "push": True},
            "share_granted": {"app": False, "email": False, "push": False},
        }
    }
    admin = await client.get("/api/v1/notifications/settings", headers={"X-User": "admin"})
    assert "feedback_received" in admin.json()["types"]


async def test_the_guards_run_first_and_the_account_is_the_session_s(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/notifications/settings", headers={"X-User": "demo"})).status_code == 403
    patched = await client.patch("/api/v1/notifications/settings", json={"types": {}}, headers={"X-User": "demo"})
    assert patched.status_code == 403
    assert (await client.get("/api/v1/notifications/settings")).status_code == 401


async def test_the_patch_follows_the_settings_rule(world: World, client: httpx.AsyncClient) -> None:
    ada = {"X-User": "ada"}
    answer = await client.patch(
        "/api/v1/notifications/settings", json={"types": {"share_granted": {"email": True}}}, headers=ada
    )
    assert answer.status_code == 200 and answer.json()["types"]["share_granted"]["email"] is True
    assert world.store.rows[1] == {"share_granted": StoredSwitches(email=True)}
    reset = await client.patch("/api/v1/notifications/settings", json={"types": {"share_granted": None}}, headers=ada)
    assert reset.json()["types"]["share_granted"]["email"] is False and world.store.rows[1] == {}
    assert (await client.patch("/api/v1/notifications/settings", json={}, headers=ada)).status_code == 200


async def test_the_patch_s_refusals_write_nothing(world: World, client: httpx.AsyncClient) -> None:
    ada = {"X-User": "ada"}
    null = await client.patch("/api/v1/notifications/settings", json={"types": None}, headers=ada)
    assert null.status_code == 422 and null.json()["code"] == "not_nullable"
    unknown = await client.patch("/api/v1/notifications/settings", json={"types": {"nope": None}}, headers=ada)
    assert unknown.status_code == 422
    not_received = await client.patch(
        "/api/v1/notifications/settings", json={"types": {"feedback_received": {"email": False}}}, headers=ada
    )
    assert not_received.status_code == 422 and not_received.json()["code"] == "notification_type_not_received"
    stale = await client.patch("/api/v1/notifications/settings", json={"timezone": "Europe/Zurich"}, headers=ada)
    assert stale.status_code == 422
    assert world.store.writes == []


async def test_a_valid_token_needs_no_account(world: World, client: httpx.AsyncClient) -> None:
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    these = await client.post(f"/api/v1/notifications/unsubscribe/{token}")
    assert these.status_code == 200 and these.json() == {"stopped": "these"}
    assert world.store.rows[1] == {"feedback_answered": StoredSwitches(email=False)}
    every = await client.post(f"/api/v1/notifications/unsubscribe/{token}/all")
    assert every.json() == {"stopped": "all"}
    assert set(world.store.rows[1]) == {"feedback_answered", "share_granted", "feedback_received"}
    assert world.public_calls == 2


async def test_a_bad_token_or_no_secret_is_400_and_a_get_unsubscribes_nobody(
    world: World, client: httpx.AsyncClient
) -> None:
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    bad = await client.post("/api/v1/notifications/unsubscribe/v1.abc.def")
    assert bad.status_code == 400 and bad.json()["code"] == "unsubscribe_invalid"
    assert (await client.get(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 405
    world.secret = None
    assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 400
    assert world.store.writes == []


async def test_the_unsubscribe_may_write_through_a_store_of_its_own(world: World) -> None:
    app = app_for(world, unsubscribe_store=lambda: world.unsubscribe_store)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        token = unsubscribe_token(SECRET, 2, "feedback_answered")
        assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 200
    assert world.store.writes == [] and 2 in world.unsubscribe_store.rows


async def test_each_caller_s_unsubscribes_are_limited(world: World) -> None:
    def address(request: Request) -> str:
        return request.headers.get("x-caller", "unknown")

    app = app_for(world, unsubscribe_limit=Budget(2, 60), client_address=address)
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            assert (
                await client.post(f"/api/v1/notifications/unsubscribe/{token}", headers={"X-Caller": "a"})
            ).status_code == 200
        refused = await client.post(f"/api/v1/notifications/unsubscribe/{token}/all", headers={"X-Caller": "a"})
        assert refused.status_code == 429 and "Retry-After" in refused.headers
        # The kit's 429 (0.34.1): the sentence names the wait the header says, and no code.
        wait = refused.headers["Retry-After"]
        assert refused.json() == {"detail": f"Too many unsubscribe requests — please try again in {wait} seconds."}
        other = await client.post(f"/api/v1/notifications/unsubscribe/{token}", headers={"X-Caller": "b"})
        assert other.status_code == 200
    assert Budget(20, 60) == UNSUBSCRIBE_LIMIT


async def test_the_window_may_be_off_and_the_peer_is_the_default_address(world: World) -> None:
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    unlimited = app_for(world, unsubscribe_limit=None)
    limited = app_for(world, unsubscribe_limit=Budget(1, 60))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=unlimited), base_url="http://test") as client:
        for _ in range(3):
            assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 200
    peerless = httpx.ASGITransport(app=limited, client=None)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=peerless, base_url="http://test") as client:
        assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 200
        assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 429


async def test_the_window_may_be_the_app_s_read_per_request_and_emptied_with_its_limits(world: World) -> None:
    """0.34.1: Kurvenschmiede's ``app.state.auth_limiters.unsubscribe``, which its test seam
    empties; the router's own ``unsubscribe_limit`` is not read then."""

    def address(request: Request) -> str:
        return request.headers.get("x-caller", "unknown")

    app = app_for(
        world,
        unsubscribe_window=lambda request: request.app.state.limiters.get("unsubscribe"),
        unsubscribe_limit=Budget(1, 60),
        unsubscribe_throttled=lambda seconds: f"Too many unsubscribe requests. Try again in {seconds} seconds.",
        client_address=address,
    )
    window = Budget(2, 60).limiter()
    app.state.limiters = {"unsubscribe": window}
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    url = f"/api/v1/notifications/unsubscribe/{token}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert [(await client.post(url, headers={"X-Caller": "a"})).status_code for _ in range(3)] == [200, 200, 429]
        assert window.count("a") == 2
        refused = await client.post(f"{url}/all", headers={"X-Caller": "a"})
        wait = refused.headers["Retry-After"]
        assert refused.json() == {"detail": f"Too many unsubscribe requests. Try again in {wait} seconds."}
        window.reset()
        assert (await client.post(url, headers={"X-Caller": "a"})).status_code == 200
        # A window of None from the app charges nothing.
        app.state.limiters = {}
        assert [(await client.post(url, headers={"X-Caller": "a"})).status_code for _ in range(3)] == [200] * 3


async def test_the_429_may_be_the_app_s_own_sentence(world: World) -> None:
    app = app_for(world, unsubscribe_limit=Budget(1, 60), unsubscribe_throttled="Slow down.")
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"/api/v1/notifications/unsubscribe/{token}")).status_code == 200
        refused = await client.post(f"/api/v1/notifications/unsubscribe/{token}")
    assert (refused.status_code, refused.json()) == (429, {"detail": "Slow down."})
    assert "Retry-After" in refused.headers


async def test_knobs_beside_the_switches(world: World) -> None:
    """keksdose: the quiet hours, the digest and its threshold in the same resource."""
    app = app_for(world, body=KnobsPatch, response=KnobsResponse, knobs=lambda: world.knobs)
    ada = {"X-User": "ada"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        fresh = (await client.get("/api/v1/notifications/settings", headers=ada)).json()
        assert fresh["digest_cadence"] == "weekly" and fresh["quiet_hours_start"] is None
        changed = await client.patch(
            "/api/v1/notifications/settings",
            json={"quiet_hours_start": "22:00", "quiet_hours_end": "07:00", "low_balance_threshold": 50},
            headers=ada,
        )
        assert changed.status_code == 200
        assert changed.json()["quiet_hours_start"] == "22:00" and changed.json()["low_balance_threshold"] == 50
        assert world.knobs.rows[1] == {
            "quiet_hours_start": "22:00",
            "quiet_hours_end": "07:00",
            "low_balance_threshold": 50,
        }
        null = await client.patch("/api/v1/notifications/settings", json={"digest_cadence": None}, headers=ada)
        assert null.status_code == 422 and null.json()["code"] == "not_nullable"
        cleared = await client.patch("/api/v1/notifications/settings", json={"quiet_hours_start": None}, headers=ada)
        assert cleared.json()["quiet_hours_start"] is None
        only_types = await client.patch(
            "/api/v1/notifications/settings", json={"types": {"share_granted": {"app": True}}}, headers=ada
        )
        assert (
            only_types.json()["types"]["share_granted"]["app"] is True
            and only_types.json()["low_balance_threshold"] == 50
        )


def test_a_body_without_its_registry_or_its_knobs_is_refused_when_built(world: World) -> None:
    class NoRegistry(NotificationSettingsUpdate):
        pass

    with pytest.raises(TypeError, match="registry is unset"):
        app_for(world, body=NoRegistry)
    with pytest.raises(ValueError, match="pass knobs"):
        app_for(world, body=KnobsPatch)


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.notifications.settings_router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.notifications.settings_router")
