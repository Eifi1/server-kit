"""The dev switch's routes over HTTP (``eifi1_server_kit.dev_switch.router``, round A of the kit
inventory A8): keksdose's, Kurvenschmiede's and kastlan's two routes, written once.

A FastAPI app built as an app builds it — its own sign-in by a header, a demo guard, an
in-memory switcher, ``install_contract_error_handlers``, the router at ``/api/v1``.

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI.
"""

import datetime as dt
import importlib
import sys
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from eifi1_server_kit.dev_switch import (
    DEV_SWITCH_PATH,
    DevSwitchAnswer,
    DevSwitchError,
    DevSwitchErrorCode,
    DevSwitchRequest,
)
from eifi1_server_kit.dev_switch.router import DevSwitchDeps, DevSwitcher, dev_switch_router
from eifi1_server_kit.errors import install_contract_error_handlers

URL = f"/api/v1{DEV_SWITCH_PATH}"
ROLES = ("ADMIN", "MEMBER", "REVIEWER")
PLANS = ("free", "pro")


class Account:
    def __init__(self, name: str) -> None:
        self.name = name
        self.role = "ADMIN"
        self.plan = "free"
        self.today: dt.date | None = None


ACCOUNTS: dict[str, Account] = {}


class Switcher:
    """The app's half: the caller's own row, here in memory."""

    def __init__(self, account: Account) -> None:
        self.account = account

    async def current(self) -> DevSwitchAnswer:
        return DevSwitchAnswer(role=self.account.role, plan=self.account.plan, today=self.account.today)

    async def switch(self, request: DevSwitchRequest) -> DevSwitchAnswer:
        if request.plan is not None and self.account.role == "REVIEWER":
            raise DevSwitchError(DevSwitchErrorCode.DEV_SWITCH_REFUSED, "This role has no plan of its own.")
        if request.role is not None:
            self.account.role = request.role
        if request.plan is not None:
            self.account.plan = request.plan
        if request.sets_today:
            self.account.today = request.today
        return await self.current()


async def signed_in(x_user: Annotated[str | None, Header()] = None) -> Account:
    if x_user is None or x_user not in ACCOUNTS:
        raise HTTPException(401, "Not authenticated")
    return ACCOUNTS[x_user]


async def switcher(x_user: Annotated[str | None, Header()] = None) -> DevSwitcher:
    return Switcher(await signed_in(x_user))


async def not_a_demo(x_user: Annotated[str | None, Header()] = None) -> None:
    if x_user == "demo":
        raise DevSwitchError(DevSwitchErrorCode.DEV_SWITCH_REFUSED, "A demo account cannot switch its role or plan")


class Gate:
    open = True

    def __call__(self) -> bool:
        return self.open


@pytest.fixture(autouse=True)
def _accounts() -> None:
    ACCOUNTS.clear()
    ACCOUNTS.update({name: Account(name) for name in ("ada", "demo")})


def _app(gate: Callable[[], bool], **deps: Any) -> FastAPI:
    app = FastAPI()
    options: dict[str, Any] = {"gate": gate, "switcher": switcher, "roles": ROLES, "plans": PLANS} | deps
    app.include_router(dev_switch_router(DevSwitchDeps(**options)), prefix="/api/v1")
    install_contract_error_handlers(app)
    return app


@pytest.fixture
def gate() -> Gate:
    return Gate()


@pytest.fixture
async def client(gate: Gate) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_app(gate, guards=(not_a_demo,), clock=True))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_the_probe_answers_the_role_and_plan_in_effect(client: httpx.AsyncClient) -> None:
    response = await client.get(URL, headers={"x-user": "ada"})
    assert response.json() == {"role": "ADMIN", "plan": "free", "today": None}


async def test_a_switch_writes_the_app_s_spelling_and_answers_what_is_in_effect(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, headers={"x-user": "ada"}, json={"role": "member", "plan": "PRO"})
    assert response.json() == {"role": "MEMBER", "plan": "pro", "today": None}
    # A lesser role switches back: any signed-in account, never only an admin.
    response = await client.post(URL, headers={"x-user": "ada"}, json={"role": "ADMIN"})
    assert response.json()["role"] == "ADMIN"


async def test_the_dev_clock_is_taken_and_cleared(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, headers={"x-user": "ada"}, json={"today": "2026-10-31"})
    assert response.json()["today"] == "2026-10-31"
    response = await client.post(URL, headers={"x-user": "ada"}, json={"today": None})
    assert response.json()["today"] is None


async def test_what_the_app_does_not_offer_is_a_coded_422(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, headers={"x-user": "ada"}, json={"role": "OWNER"})
    assert response.status_code == 422 and response.json()["code"] == "dev_switch_unknown_role"
    response = await client.post(URL, headers={"x-user": "ada"}, json={"plan": "enterprise"})
    assert response.status_code == 422 and response.json()["code"] == "dev_switch_unknown_plan"
    response = await client.post(URL, headers={"x-user": "ada"}, json={})
    assert response.status_code == 422  # at least one of them, Pydantic's


async def test_the_app_s_own_refusal_is_its_409(client: httpx.AsyncClient) -> None:
    await client.post(URL, headers={"x-user": "ada"}, json={"role": "REVIEWER"})
    response = await client.post(URL, headers={"x-user": "ada"}, json={"plan": "pro"})
    assert response.status_code == 409 and response.json()["code"] == "dev_switch_refused"


async def test_a_guard_refuses_before_the_switch(client: httpx.AsyncClient) -> None:
    for method in ("GET", "POST"):
        response = await client.request(method, URL, headers={"x-user": "demo"}, json={"role": "ADMIN"})
        assert response.status_code == 409 and response.json()["code"] == "dev_switch_refused", method
    assert ACCOUNTS["demo"].role == "ADMIN" and ACCOUNTS["demo"].plan == "free"


async def test_nobody_signed_in_is_a_401_while_the_gate_is_open(client: httpx.AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401


async def test_a_shut_gate_is_a_404_to_anybody_before_anything_else(client: httpx.AsyncClient, gate: Gate) -> None:
    gate.open = False
    for headers in ({}, {"x-user": "ada"}, {"x-user": "demo"}):
        for method in ("GET", "POST"):
            response = await client.request(method, URL, headers=headers, json={"role": "MEMBER"})
            assert response.status_code == 404 and response.json()["code"] == "dev_switch_disabled"
    assert ACCOUNTS["ada"].role == "ADMIN"


async def test_without_the_clock_a_date_is_refused() -> None:
    transport = httpx.ASGITransport(app=_app(lambda: True))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(URL, headers={"x-user": "ada"}, json={"today": "2026-10-31"})
    assert response.status_code == 422 and response.json()["code"] == "dev_switch_no_clock"


async def test_an_app_answers_the_switch_with_its_own_model() -> None:
    """kastlan's: the role is in the token, so the switch answers a fresh session."""

    class Session(BaseModel):
        access_token: str

    class Minting(Switcher):
        async def switch(self, request: DevSwitchRequest) -> Session:  # type: ignore[override]
            await super().switch(request)
            return Session(access_token=f"token-for-{self.account.role}")

    async def minting(x_user: Annotated[str | None, Header()] = None) -> DevSwitcher:
        return Minting(await signed_in(x_user))

    app = _app(lambda: True, switcher=minting, answer_model=Session)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(URL, headers={"x-user": "ada"}, json={"role": "MEMBER"})
    assert response.json() == {"access_token": "token-for-MEMBER"}


def test_the_routes_stay_out_of_the_schema() -> None:
    app = _app(lambda: True)
    assert DEV_SWITCH_PATH not in str(app.openapi()["paths"])


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.dev_switch.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"dev_switch\.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.dev_switch.router")
