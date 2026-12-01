"""The legal change's routes (0.34): the public in-app list and the admin's standing and send,
over HTTP on the fakes, mounted as an app mounts them.

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI.
"""

import importlib
import sys
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException

from eifi1_server_kit.app_routes import DeferredRouter, mount
from eifi1_server_kit.errors import install_contract_error_handlers
from eifi1_server_kit.legal.router import LegalAdminDeps, legal_admin_router, legal_router
from eifi1_server_kit.legal.testing import InMemoryLegalChangeMails
from tests.legal._world import LATE, LATER, PRIVACY, TERMS, Mailer, legal_for, store_of

STORE: InMemoryLegalChangeMails = store_of(1, 2)


async def require_admin(x_role: Annotated[str | None, Header()] = None) -> None:
    if x_role != "admin":
        raise HTTPException(403, "Admins only")


def legal_store() -> InMemoryLegalChangeMails:
    return STORE


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    global STORE
    STORE = store_of(1, 2)
    legal = legal_for(Mailer())
    app = FastAPI()
    public = legal_router(legal)
    admin = legal_admin_router(LegalAdminDeps(legal=legal, store=legal_store, guards=(require_admin,)))
    assert isinstance(public, DeferredRouter) and isinstance(admin, DeferredRouter)
    mount(app, public, prefix="/api/v1")
    mount(app, admin, prefix="/api/v1")
    install_contract_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as made:
        yield made


async def test_the_in_app_list_is_public(client: httpx.AsyncClient) -> None:
    answer = await client.get("/api/v1/legal/changes")
    assert answer.status_code == 200
    assert answer.json() == [
        {"page": "privacy", "effective": "2026-12-20", "href": None},
        {"page": "terms", "effective": "2027-01-05", "href": None},
        {"page": "privacy", "effective": "2027-01-05", "href": "/privacy?v=2"},
    ]


async def test_the_admin_routes_are_the_admin_s(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/admin/legal-changes")).status_code == 403
    sent = await client.post("/api/v1/admin/legal-changes/send", json={"key": TERMS.key})
    assert sent.status_code == 403 and STORE.rows == set()


async def test_the_admin_sees_each_change_and_sends_a_batch(client: httpx.AsyncClient) -> None:
    admin = {"X-Role": "admin"}
    standing = (await client.get("/api/v1/admin/legal-changes", headers=admin)).json()
    assert [(row["key"], row["send"], row["mailed"]) for row in standing] == [
        (LATE.key, "too_late", 0),
        (TERMS.key, "open", 0),
        (PRIVACY.key, "open", 0),
        (LATER.key, "not_yet", 0),
    ]
    sent = await client.post("/api/v1/admin/legal-changes/send", json={"key": TERMS.key}, headers=admin)
    assert sent.status_code == 200
    assert sent.json() == {
        "key": TERMS.key,
        "sent": 2,
        "skipped": 0,
        "failed": 0,
        "complete": True,
        "stopped": "done",
        "recipients": 2,
        "mailed": 2,
    }


async def test_the_send_s_refusals(client: httpx.AsyncClient) -> None:
    admin = {"X-Role": "admin"}
    unknown = await client.post("/api/v1/admin/legal-changes/send", json={"key": "terms:1999-01-01"}, headers=admin)
    assert unknown.status_code == 404 and unknown.json()["code"] == "legal_change_unknown"
    late = await client.post("/api/v1/admin/legal-changes/send", json={"key": LATE.key}, headers=admin)
    assert late.status_code == 409 and "announce it again" in late.json()["detail"]
    for body in ({"key": ""}, {"key": "x" * 41}, {"key": TERMS.key, "more": 1}, {}):
        assert (await client.post("/api/v1/admin/legal-changes/send", json=body, headers=admin)).status_code == 422


def test_the_admin_routes_need_a_guard() -> None:
    with pytest.raises(ValueError, match="need a guard"):
        legal_admin_router(LegalAdminDeps(legal=legal_for(Mailer()), store=legal_store, guards=()))


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.legal.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.legal.router")
