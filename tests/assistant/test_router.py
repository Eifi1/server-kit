"""The assistant router over HTTP, on the fakes, as keksdose and kastlan would mount it.

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI,
as an app's would be.
"""

import importlib
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Header, HTTPException
from pydantic import Field

from eifi1_server_kit.app_routes import mount
from eifi1_server_kit.assistant import (
    AssistantAnswer,
    AssistantAsk,
    AssistantLimits,
    AssistantMessageOut,
    AssistantService,
    AssistantStatus,
    AssistantThreadDetail,
    AssistantThreadRow,
    AssistantThreadsResponse,
    AssistantUser,
    AssistantWire,
    DataAccess,
    Toolkit,
)
from eifi1_server_kit.assistant.router import AssistantDeps, assistant_router
from eifi1_server_kit.assistant.schemas import AssistantAskResponse
from eifi1_server_kit.assistant.testing import InMemoryAssistantStore, ScriptedAssistant
from eifi1_server_kit.errors import install_contract_error_handlers
from tests.assistant.corpus_document import corpus

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
PEOPLE = {
    "ada": AssistantUser(id=1),
    "bo": AssistantUser(id=2),
    "root": AssistantUser(id=3, roles=frozenset({"admin"})),
}
ASK = "/api/v1/assistant/ask"


class World:
    """One install: its switch, its store, its model, and what the app's gates saw."""

    def __init__(self, *, int_ids: bool = False) -> None:
        self.enabled = True
        self.lapsed: set[int] = set()
        self.store = InMemoryAssistantStore(int_ids=int_ids)
        self.model = ScriptedAssistant()
        self.limits = AssistantLimits(daily=3)
        self.wire = AssistantWire()
        self.toolkits: list[Toolkit[Any]] = []
        self.guarded = 0
        self.options: dict[str, Any] = {}

    def service(self) -> AssistantService:
        return AssistantService(
            self.store,
            self.store,
            self.model,
            corpus(),
            enabled=self.enabled,
            limits=self.limits,
            wire=self.wire,
            now=lambda: NOW,
            **self.options,
        )


def deps_for(world: World, **options: Any) -> AssistantDeps:
    async def user(x_user: Annotated[str | None, Header()] = None) -> AssistantUser:
        if x_user not in PEOPLE:
            raise HTTPException(401, "Not authenticated")
        return PEOPLE[x_user]

    async def billing(x_user: Annotated[str | None, Header()] = None) -> None:
        if x_user is not None and PEOPLE[x_user].id in world.lapsed:
            raise HTTPException(402, "read only")

    async def counted() -> None:
        world.guarded += 1

    async def toolkit(x_data: Annotated[str | None, Header()] = None) -> Toolkit[Any]:
        granted: Toolkit[Any] = Toolkit.granted([], DataAccess(False, x_data or "opted_out"), "ctx")
        world.toolkits.append(granted)
        return granted

    async def extra() -> Mapping[str, Any]:
        return {"data_opt_in": True}

    values: dict[str, Any] = {
        "service": world.service,
        "user": user,
        "toolkit": toolkit,
        "status_extra": extra,
        "guards": (counted,),
        "ask_guards": (billing,),
        "wire": world.wire,
    }
    values.update(options)
    return AssistantDeps(**values)


class KeksdoseStatus(AssistantStatus):
    data_opt_in: bool = False


# keksdose's wire: its UUID ids narrowed in every model that carries one, and its status fields.
class MessageOut(AssistantMessageOut):
    id: uuid.UUID


class ThreadRow(AssistantThreadRow):
    id: uuid.UUID


class ThreadDetail(AssistantThreadDetail):
    id: uuid.UUID
    messages: list[MessageOut]


class ThreadsResponse(AssistantThreadsResponse):
    threads: list[ThreadRow]


class AskResponse(AssistantAskResponse):
    thread: ThreadRow
    question: MessageOut
    answer: MessageOut


KEKSDOSE_WIRE = AssistantWire(
    message=MessageOut,
    thread=ThreadRow,
    detail=ThreadDetail,
    threads=ThreadsResponse,
    ask=AskResponse,
    status=KeksdoseStatus,
)


def app_for(world: World, **options: Any) -> FastAPI:
    app = FastAPI()
    mount(app, assistant_router(deps_for(world, **options)), prefix="/api/v1")
    install_contract_error_handlers(app)
    return app


Sign = Callable[..., httpx.AsyncClient]


@pytest.fixture
def world() -> World:
    world = World()
    world.wire = AssistantWire(status=KeksdoseStatus)
    return world


@pytest.fixture
async def client(world: World) -> AsyncIterator[Sign]:
    clients: list[httpx.AsyncClient] = []

    def signed_in(person: str, app: FastAPI | None = None) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app or app_for(world))
        made = httpx.AsyncClient(transport=transport, base_url="http://test", headers={"X-User": person})
        clients.append(made)
        return made

    yield signed_in
    for made in clients:
        await made.aclose()


async def test_a_conversation_over_http(client: Sign, world: World) -> None:
    ada = client("ada")
    world.model.script.append(AssistantAnswer(text="Open Security.", topic_id="setting.twofactor", model="m"))
    asked = await ada.post(ASK, json={"question": "how do I turn on 2fa", "locale": "de-CH"})
    assert asked.status_code == 201
    body = asked.json()
    thread_id = body["thread"]["id"]
    assert uuid.UUID(thread_id) and body["thread"]["subject"] == "how do I turn on 2fa"
    assert body["question"]["role"] == "USER" and body["question"]["link"] is None
    assert body["answer"]["link"] == {
        "topic_id": "setting.twofactor",
        "title": "Zwei-Faktor-Authentisierung",
        "route": "/settings/security?focus=settings-security-card",
        "tour_id": None,
    }
    assert body["answer"]["created_at"] == "2026-12-02T09:00:00Z"
    assert world.toolkits[0].reason == "opted_out"

    again = await ada.post(ASK, params={"thread_id": thread_id}, json={"question": "and passkeys?"})
    assert again.status_code == 201 and again.json()["thread"]["id"] == thread_id
    assert world.model.calls[1].history[0].body == "how do I turn on 2fa"

    listed = await ada.get("/api/v1/assistant/threads")
    assert [row["id"] for row in listed.json()["threads"]] == [thread_id]
    detail = await ada.get(f"/api/v1/assistant/threads/{thread_id}", params={"locale": "en"})
    assert [m["body"] for m in detail.json()["messages"]] == [
        "how do I turn on 2fa",
        "Open Security.",
        "and passkeys?",
        "An answer.",
    ]
    assert detail.json()["messages"][1]["link"]["title"] == "Two-factor authentication"

    status = await ada.get("/api/v1/assistant/status")
    assert status.json() == {"enabled": True, "remaining": 1, "limit": 3, "ai": True, "data_opt_in": True}

    assert (await ada.delete(f"/api/v1/assistant/threads/{thread_id}")).status_code == 204
    assert (await ada.get(f"/api/v1/assistant/threads/{thread_id}")).status_code == 404
    assert len(world.store.entries) == 2
    assert world.guarded == 7


async def test_the_refusals_answer_with_their_codes(client: Sign, world: World) -> None:
    ada, bo = client("ada"), client("bo")
    thread_id = (await ada.post(ASK, json={"question": "hi"})).json()["thread"]["id"]
    theirs = await bo.get(f"/api/v1/assistant/threads/{thread_id}")
    assert theirs.status_code == 404 and theirs.json() == {
        "detail": "Conversation not found",
        "code": "assistant_not_found",
    }
    assert (await bo.post(ASK, params={"thread_id": thread_id}, json={"question": "hi"})).status_code == 404
    assert (await bo.delete(f"/api/v1/assistant/threads/{thread_id}")).status_code == 404
    assert (await ada.get("/api/v1/assistant/threads/not-a-uuid")).status_code == 422
    blank = await ada.post(ASK, json={"question": "   "})
    assert blank.status_code == 400 and blank.json()["code"] == "assistant_empty_question"
    assert (await ada.post(ASK, json={"question": ""})).status_code == 422
    await ada.post(ASK, json={"question": "two"})
    await ada.post(ASK, json={"question": "three"})
    spent = await ada.post(ASK, json={"question": "four"})
    assert spent.status_code == 429
    assert spent.json() == {"detail": "Daily limit of 3 questions reached", "code": "assistant_quota", "limit": 3}
    world.lapsed.add(2)
    assert (await bo.post(ASK, json={"question": "hi"})).status_code == 402
    assert (await bo.get("/api/v1/assistant/threads")).status_code == 200, "a lapsed account still reads"
    assert (await client("nobody").get("/api/v1/assistant/status")).status_code == 401


async def test_while_off_only_the_status_answers(client: Sign, world: World) -> None:
    world.enabled = False
    world.lapsed.add(1)
    ada = client("ada")
    status = await ada.get("/api/v1/assistant/status")
    assert status.status_code == 200 and status.json()["enabled"] is False and status.json()["remaining"] == 0
    for response in (
        await ada.get("/api/v1/assistant/threads"),
        await ada.get(f"/api/v1/assistant/threads/{uuid.uuid4()}"),
        await ada.delete(f"/api/v1/assistant/threads/{uuid.uuid4()}"),
        # The switch answers before the billing gate.
        await ada.post(ASK, json={"question": "hi"}),
    ):
        assert response.status_code == 404 and response.json()["code"] == "assistant_disabled"
    assert world.toolkits == []


async def test_an_ask_while_off_signs_in_and_reads_its_body_first(client: Sign, world: World) -> None:
    """0.35, keksdose's order: the sign-in, the body, then the switch — a switched-off install
    tells an anonymous caller to sign in and a malformed body that it is one (each was a 404)."""
    world.enabled = False
    assert (await client("nobody").post(ASK, json={"question": "hi"})).status_code == 401
    malformed = await client("ada").post(ASK, json={"question": ""})
    assert malformed.status_code == 422 and [error["loc"] for error in malformed.json()["detail"]] == [
        ["body", "question"]
    ]
    assert world.model.calls == [] and world.store.entries == []


async def test_a_toolkit_may_be_a_function_of_the_validated_body(client: Sign, world: World) -> None:
    """0.35: keksdose's tools write their headlines in the ask's ``locale``. Its toolkit
    dependency answers a function of the body — the app's ``ask_body``, read once — called once
    the switch and the ask guards have let the question through."""

    class KeksdoseAsk(AssistantAsk):
        locale: str = Field(default="en", max_length=8)

    seen: list[AssistantAsk] = []

    async def toolkit(x_data: Annotated[str | None, Header()] = None) -> Callable[[AssistantAsk], Toolkit[Any]]:
        def for_ask(body: AssistantAsk) -> Toolkit[Any]:
            seen.append(body)
            return Toolkit.granted([], DataAccess(False, x_data or "opted_out"), body.locale)

        return for_ask

    world.wire = AssistantWire(ask_body=KeksdoseAsk)
    app = app_for(world, toolkit=toolkit)
    ada, bo = client("ada", app), client("bo", app)
    assert (await ada.post(ASK, json={"question": "hi", "locale": "de-CH"})).status_code == 201
    assert isinstance(seen[0], KeksdoseAsk) and world.model.calls[0].toolkit.context == "de-CH"
    malformed = await ada.post(ASK, json={"question": "", "locale": "zh-Hant-TW"})
    assert malformed.status_code == 422, "each error once: the body is read in one place"
    assert sorted(error["loc"][-1] for error in malformed.json()["detail"]) == ["locale", "question"]
    world.lapsed.add(2)
    assert (await bo.post(ASK, json={"question": "hi"})).status_code == 402
    world.enabled = False
    assert (await ada.post(ASK, json={"question": "hi"})).status_code == 404
    assert len(seen) == 1


async def test_the_apps_own_routes_follow_the_status_behind_the_guards(client: Sign, world: World) -> None:
    """0.35, ``after_status``: keksdose's ``PUT /data-consent`` on the kit's prefix and tags, its
    guards in front, answering while the switch is off as the status does."""
    consent = APIRouter()

    @consent.put("/data-consent")
    async def set_data_consent() -> dict[str, bool]:
        return {"data_opt_in": True}

    world.enabled = False
    app = app_for(world, after_status=consent)
    answered = await client("ada", app).put("/api/v1/assistant/data-consent")
    assert answered.status_code == 200 and answered.json() == {"data_opt_in": True}
    assert world.guarded == 1
    assert list(app.openapi()["paths"])[:2] == ["/api/v1/assistant/status", "/api/v1/assistant/data-consent"]


async def test_kastlans_integer_ids_and_role_gated_links(client: Sign) -> None:
    world = World(int_ids=True)
    world.model.script += [
        AssistantAnswer(text="See Administration.", topic_id="page.admin", model="m"),
        AssistantAnswer(text="See Administration.", topic_id="page.admin", model="m"),
    ]
    app = app_for(world, thread_id_type=int, status_extra=lambda: {})
    root, ada = client("root", app), client("ada", app)
    asked = (await root.post(ASK, json={"question": "users"})).json()
    assert asked["thread"]["id"] == 1 and asked["answer"]["link"]["route"] == "/admin"
    assert (await ada.post(ASK, json={"question": "users"})).json()["answer"]["link"] is None
    assert (await root.get("/api/v1/assistant/threads/1")).json()["id"] == 1
    assert (await root.get("/api/v1/assistant/threads/abc")).status_code == 422
    assert (await root.get("/api/v1/assistant/status")).json() == {
        "enabled": True,
        "remaining": 2,
        "limit": 3,
        "ai": True,
    }


async def test_the_defaults_grant_no_tools_and_add_no_fields(client: Sign) -> None:
    world = World()
    app = FastAPI()
    deps = AssistantDeps(service=world.service, user=lambda: PEOPLE["ada"])
    mount(app, assistant_router(deps, prefix="/help", tags=["help"]), prefix="/api")
    assert (await client("ada", app).post("/api/help/ask", json={"question": "hi"})).status_code == 201
    assert world.model.calls[0].toolkit.specs == () and world.model.calls[0].toolkit.reason is None
    assert (await client("ada", app).get("/api/help/status")).json() == {
        "enabled": True,
        "remaining": 2,
        "limit": 3,
        "ai": True,
    }
    assert app.openapi()["paths"]["/api/help/ask"]["post"]["tags"] == ["help"]


async def test_an_app_narrows_the_ids_in_its_schema() -> None:
    world = World()
    world.wire = KEKSDOSE_WIRE
    schema = app_for(world).openapi()["components"]["schemas"]
    assert schema["MessageOut"]["properties"]["id"] == {"type": "string", "format": "uuid", "title": "Id"}
    assert schema["AskResponse"]["properties"]["answer"] == {"$ref": "#/components/schemas/MessageOut"}
    transport = httpx.ASGITransport(app=app_for(world))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers={"X-User": "ada"}) as ada:
        assert (await ada.post(ASK, json={"question": "hi"})).status_code == 201


async def test_keksdose_s_refusals_are_its_sentences_alone(client: Sign, world: World) -> None:
    """``coded_refusals=False``: the status and the sentence keksdose's ``HTTPException`` s
    answered, with no code and no limit beside them."""
    world.options = {"coded_refusals": False}
    ada, bo = client("ada"), client("bo")
    thread_id = (await ada.post(ASK, json={"question": "hi"})).json()["thread"]["id"]
    theirs = await bo.get(f"/api/v1/assistant/threads/{thread_id}")
    assert (theirs.status_code, theirs.json()) == (404, {"detail": "Conversation not found"})
    blank = await ada.post(ASK, json={"question": "   "})
    assert (blank.status_code, blank.json()) == (400, {"detail": "Empty question"})
    await ada.post(ASK, json={"question": "two"})
    await ada.post(ASK, json={"question": "three"})
    spent = await ada.post(ASK, json={"question": "four"})
    assert (spent.status_code, spent.json()) == (429, {"detail": "Daily limit of 3 questions reached"})
    world.enabled = False
    off = await ada.get("/api/v1/assistant/threads")
    assert (off.status_code, off.json()) == (404, {"detail": "The help assistant is not available"})


async def test_the_locale_caps_are_the_app_s(client: Sign, world: World) -> None:
    """The thread's ``?locale=`` is held to 10 characters unless the app takes any (keksdose's,
    whose links then fall back to the corpus's default language); the ask body's cap is its
    ``wire.ask_body``'s (keksdose's 8)."""

    class KeksdoseAsk(AssistantAsk):
        locale: str = Field(default="en", max_length=8)

    ada = client("ada")
    world.model.script.append(AssistantAnswer(text="Open Security.", topic_id="setting.twofactor", model="m"))
    thread_id = (await ada.post(ASK, json={"question": "hi", "locale": "zh-Hant-TW"})).json()["thread"]["id"]
    detail = f"/api/v1/assistant/threads/{thread_id}"
    assert (await ada.get(detail, params={"locale": "zh-Hant-TW"})).status_code == 200
    assert (await ada.get(detail, params={"locale": "x" * 11})).status_code == 422

    world.wire = AssistantWire(ask_body=KeksdoseAsk)
    app = app_for(world, locale_max_length=None)
    ada = client("ada", app)
    unbounded = await ada.get(detail, params={"locale": "x" * 40})
    assert unbounded.status_code == 200
    assert unbounded.json()["messages"][1]["link"]["title"] == "Two-factor authentication"
    assert (await ada.post(ASK, json={"question": "hi", "locale": "zh-Hant-TW"})).status_code == 422
    assert (await ada.post(ASK, json={"question": "hi", "locale": "de-CH"})).status_code == 201
    schema = app.openapi()
    assert schema["components"]["schemas"]["KeksdoseAsk"]["properties"]["locale"]["maxLength"] == 8
    parameters = schema["paths"]["/api/v1/assistant/threads/{thread_id}"]["get"]["parameters"]
    [locale] = [parameter for parameter in parameters if parameter["name"] == "locale"]
    assert "maxLength" not in locale["schema"]


def test_the_module_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.assistant.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"assistant.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.assistant.router")
