"""``POST /auth/demo-session`` (0.34): the gate, the mint and one session on the account layer,
over the account layer's fakes (``tests/auth/_world.py``), mounted as an app mounts it.

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI.
"""

import importlib
import sys
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import Request
from pydantic import BaseModel, ConfigDict

from eifi1_server_kit.app_routes import DeferredRouter, mount
from eifi1_server_kit.auth.router import account_service, install_account_layer
from eifi1_server_kit.auth.schemas import TokenResponse, UserResponse
from eifi1_server_kit.demo import DEMO_FIRST_NAME, DemoGate, DemoSettings, demo_address
from eifi1_server_kit.demo.router import DemoSessionDeps, demo_session_router
from tests.auth._world import BASE, World
from tests.auth_fakes import MemoryUser


class DemoResponse(UserResponse):
    is_demo: bool = False


class FakeDemoAccounts:
    """The demo's accounts on the world's memory store: ready or not, what a start reaped."""

    def __init__(self, world: World, *, ready: bool = True) -> None:
        self.world = world
        self.ready = ready
        self.reaps: list[tuple[datetime, int]] = []
        self.minted: list[MemoryUser] = []

    async def is_ready(self) -> bool:
        return self.ready

    async def count_live(self, *, cutoff: datetime) -> int:
        return sum(1 for user in self.minted if user.created_at >= cutoff)

    async def reap(self, *, cutoff: datetime, limit: int) -> int:
        self.reaps.append((cutoff, limit))
        return 0

    async def mint(self, *, created_at: datetime, locale: str) -> MemoryUser:
        user = self.world.users.seed(
            email=demo_address("staunlabor.example"),
            first_name=DEMO_FIRST_NAME,
            last_name="",
            locale=locale,
            created_at=created_at,
            email_verified_at=created_at,
        )
        self.minted.append(user)
        return user


def _ip(request: Request) -> str:
    return request.headers.get("x-test-ip", "198.51.100.1")


class DemoWorld:
    def __init__(self, *, ready: bool = True, **options: Any) -> None:
        self.world = World()
        self.accounts = FakeDemoAccounts(self.world, ready=ready)
        self.started: list[int] = []
        values: dict[str, Any] = {
            "accounts": lambda: self.accounts,
            "locale": lambda locale: locale if locale in {"de-CH", "en", "fr"} else "de-CH",
            "client_address": _ip,
            "now": self.world.clock,
            "token_model": TokenResponse[DemoResponse],
            "me_model": DemoResponse,
            "started": self._started,
        }
        values.update(options)
        router = demo_session_router(DemoSessionDeps(**values))
        assert isinstance(router, DeferredRouter)
        mount(self.world.app, router, prefix=BASE)
        install_account_layer(self.world.app, self.world.deps)
        self.world.app.state.demo_gate = DemoGate(
            DemoSettings(demo_session_enabled=True, demo_session_max_live=2, demo_session_rate_max=4)
        )

    async def _started(self, request: Request, user: MemoryUser) -> None:
        self.started.append(user.id)


@pytest.fixture
async def demo() -> AsyncIterator[DemoWorld]:
    built = DemoWorld()
    async with built.world.client:
        yield built


async def test_a_start_mints_an_account_and_its_one_session(demo: DemoWorld) -> None:
    answer = await demo.world.call("POST", "/auth/demo-session", json={"locale": "fr"})
    assert answer.status_code == 201, answer.text
    body = answer.json()
    assert body["refresh_token"] is None and body["token_type"] == "bearer"
    (user,) = demo.accounts.minted
    assert body["user"]["id"] == user.id and body["user"]["locale"] == "fr" and body["user"]["email_verified"]
    assert datetime.fromisoformat(body["expires_at"]) == demo.world.clock() + timedelta(hours=24)
    assert demo.started == [user.id]
    me = await demo.world.call("GET", "/auth/me", token=body["access_token"])
    assert me.status_code == 200 and me.json()["id"] == user.id
    (session,) = demo.world.sessions.rows.values()
    assert session.ip_address == "198.51.100.1" and session.user_id == user.id
    assert demo.accounts.reaps == [(demo.world.clock() - timedelta(hours=24), 20)]


async def test_no_body_or_a_language_the_app_does_not_have_is_its_default(demo: DemoWorld) -> None:
    assert (await demo.world.call("POST", "/auth/demo-session")).status_code == 201
    assert (await demo.world.call("POST", "/auth/demo-session", json={"locale": "xx"})).status_code == 201
    assert [user.locale for user in demo.accounts.minted] == ["de-CH", "de-CH"]
    assert (await demo.world.call("POST", "/auth/demo-session", json={"locale": "x" * 17})).status_code == 422
    assert (await demo.world.call("POST", "/auth/demo-session", json={"name": "Ada"})).status_code == 422


async def test_the_gate_s_refusals_are_coded(demo: DemoWorld) -> None:
    for _ in range(2):
        assert (await demo.world.call("POST", "/auth/demo-session")).status_code == 201
    full = await demo.world.call("POST", "/auth/demo-session")
    assert full.status_code == 429 and full.json()["code"] == "demo_capacity"
    demo.accounts.ready = False
    demo.accounts.minted.clear()
    not_ready = await demo.world.call("POST", "/auth/demo-session")
    assert not_ready.status_code == 503 and not_ready.json()["code"] == "demo_not_ready"
    limited = await demo.world.call("POST", "/auth/demo-session")
    assert limited.status_code == 429 and limited.json()["code"] == "demo_rate_limited"
    assert "Retry-After" in limited.headers
    other = await demo.world.call("POST", "/auth/demo-session", headers={"X-Test-IP": "203.0.113.7"})
    assert other.status_code == 503, "the window is per caller"


async def test_the_switch_off_is_404() -> None:
    built = DemoWorld()
    built.world.app.state.demo_gate = DemoGate(DemoSettings())
    async with built.world.client:
        off = await built.world.call("POST", "/auth/demo-session")
    assert off.status_code == 404 and off.json()["code"] == "demo_disabled"


async def test_the_app_s_own_service_and_the_plain_answer() -> None:
    """A router built where ``AuthDeps`` exist (``account_service(deps)``), the kit's models."""
    world = World()
    accounts = FakeDemoAccounts(world)
    router = demo_session_router(
        DemoSessionDeps(
            accounts=lambda: accounts,
            locale=lambda locale: locale or "en",
            service=account_service(world.deps),
            now=world.clock,
        ),
        prefix="/demo",
        tags=("demo",),
    )
    mount(world.app, router, prefix=BASE)
    world.app.state.demo_gate = DemoGate(DemoSettings(demo_session_enabled=True))
    async with world.client:
        answer = await world.call("POST", "/demo/demo-session")
    assert answer.status_code == 201 and "is_demo" not in answer.json()["user"]
    assert world.app.openapi()["paths"][f"{BASE}/demo/demo-session"]["post"]["tags"] == ["demo"]


# ── An app's own models, written out (Kurvenschmiede's ``domain/schemas/auth.py``) ───────────
#
# Not subclasses of the kit's: Kurvenschmiede writes the fields out so its frontend's mirror test can
# read them. mypy --strict runs over this module (``[tool.mypy] files``, ``warn_unused_ignores``), so
# the deps below type-check with no ``type: ignore`` comment — the typed half of this test (0.34.1).


class SpelledOutUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    first_name: str
    last_name: str
    locale: str
    email_verified: bool = False
    totp_enabled: bool = False


class SpelledOutToken(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    user: SpelledOutUser
    expires_at: datetime | None = None


async def test_an_app_s_own_models_need_no_ignore() -> None:
    world = World()
    accounts = FakeDemoAccounts(world)
    deps = DemoSessionDeps(
        accounts=lambda: accounts,
        locale=lambda locale: locale or "en",
        service=account_service(world.deps),
        now=world.clock,
        token_model=SpelledOutToken,
        me_model=SpelledOutUser,
    )
    mount(world.app, demo_session_router(deps), prefix=BASE)
    world.app.state.demo_gate = DemoGate(DemoSettings(demo_session_enabled=True))
    async with world.client:
        answer = await world.call("POST", "/auth/demo-session")
    assert answer.status_code == 201, answer.text
    body = answer.json()
    assert set(body["user"]) == set(SpelledOutUser.model_fields) and body["user"]["email_verified"] is True
    assert body["refresh_token"] is None and body["expires_at"] is not None


def test_a_token_model_without_the_answer_s_fields_is_refused_when_built() -> None:
    class Partial(BaseModel):
        access_token: str
        user: SpelledOutUser

    with pytest.raises(TypeError, match=r"Partial has no expires_at, refresh_token: the demo's answer"):
        demo_session_router(DemoSessionDeps(accounts=lambda: None, locale=str, token_model=Partial))


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.demo.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.demo.router")
