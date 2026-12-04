"""The assistant's OpenAPI document: the kit's default, pinned, and keksdose's, kept its own.

No ``from __future__ import annotations``: the routes below are read by FastAPI.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, status
from pydantic import BaseModel, Field

from eifi1_server_kit.app_routes import mount
from eifi1_server_kit.assistant import (
    AssistantAsk,
    AssistantAskResponse,
    AssistantLink,
    AssistantMessageOut,
    AssistantStatusBase,
    AssistantThreadDetail,
    AssistantThreadRow,
    AssistantThreadsResponse,
    AssistantWire,
    DataAccess,
    Toolkit,
)
from eifi1_server_kit.assistant.router import (
    AssistantDeps,
    AssistantOperation,
    AssistantOperations,
    assistant_router,
)

#: The document of an app that passes no option, as 0.35.0.dev1 (c784c11) built it: every
#: path in order, and the ``Assistant*`` schemas (FastAPI's own validation errors left out).
DEFAULT_DOCUMENT = json.loads((Path(__file__).parent / "default_document.json").read_text())


def _service() -> None: ...


def _user() -> None: ...


def _pinned_part(document: dict[str, Any]) -> str:
    """The pinned part as text, so the comparison sees the ORDER of paths and properties too."""
    schemas = {
        name: schema for name, schema in document["components"]["schemas"].items() if name.startswith("Assistant")
    }
    return json.dumps({"paths": document["paths"], "schemas": schemas}, indent=2, ensure_ascii=False)


def test_the_default_document_is_unchanged() -> None:
    """The kit's defaults: its operation ids, summaries and descriptions, its five paths in their
    order, ``AssistantStatus`` with ``ai`` and the kit's ``AssistantLink`` — what Kurvenschmiede
    or kastlan would mount sees no change from the options an app may pass."""
    app = FastAPI()
    mount(app, assistant_router(AssistantDeps(service=_service, user=_user)), prefix="/api/v1")
    assert _pinned_part(app.openapi()) == json.dumps(DEFAULT_DOCUMENT, indent=2, ensure_ascii=False)


# --- keksdose's document (0.35) ----------------------------------------------------------------
# keksdose's own routes and models as they were written before its port (`adapters/api/
# assistant_router.py`, `domain/schemas/assistant.py`; its docstrings shortened, their shape
# kept): the reference its generated client types are checked against. Its dependencies here
# take no parameters, as the kit's side's do: what is compared is what the kit decides.


class Keksdose:
    """Its models under their own names, which are the schemas' names in the document."""

    class AssistantLink(BaseModel):
        """Where an answer points. Resolved server-side from the stored corpus id, so a
        screen that has been renamed since simply stops offering a button."""

        topic_id: str
        title: str
        route: str
        tour_id: str | None = None

    class AssistantMessageOut(BaseModel):
        id: uuid.UUID
        role: str
        body: str
        created_at: datetime
        link: Keksdose.AssistantLink | None = None
        data_question: bool = False
        used_data: bool = False
        tools_used: list[str] = []
        answered: bool = True

    class AssistantThreadRow(BaseModel):
        id: uuid.UUID
        subject: str
        last_message_at: datetime
        created_at: datetime

    class AssistantThreadDetail(AssistantThreadRow):
        messages: list[Keksdose.AssistantMessageOut]

    class AssistantStatus(BaseModel):
        """What the client needs before it offers the feature at all."""

        enabled: bool
        remaining: int
        limit: int
        data_opt_in: bool = False
        data_remaining: int = -1

    class AssistantDataConsent(BaseModel):
        """The body of ``PUT /assistant/data-consent``."""

        opt_in: bool

    class AssistantThreadsResponse(BaseModel):
        """Just the list."""

        threads: list[Keksdose.AssistantThreadRow]

    class AssistantAsk(BaseModel):
        question: str = Field(min_length=1, max_length=500)
        locale: str = Field(default="en", max_length=8)

    class AssistantAskResponse(BaseModel):
        thread: Keksdose.AssistantThreadRow
        question: Keksdose.AssistantMessageOut
        answer: Keksdose.AssistantMessageOut


def _session() -> None: ...


def _keksdoses_own_app() -> FastAPI:
    router = APIRouter(prefix="/assistant", tags=["assistant"])

    @router.get("/status", response_model=Keksdose.AssistantStatus)
    async def status_endpoint(session: None = Depends(_session), user: None = Depends(_user)) -> Any:
        """Whether to offer the feature, and how many questions are left today.

        The ONE route that answers while the assistant is off — with ``enabled: false``,
        so the client can hide the entry point instead of showing a door that 404s.
        """

    @router.put("/data-consent", response_model=Keksdose.AssistantStatus)
    async def set_data_consent(
        payload: Keksdose.AssistantDataConsent, session: None = Depends(_session), user: None = Depends(_user)
    ) -> Any:
        """*"May the assistant look at my own figures?"* — the third gate (live #300 rework)."""

    @router.get("/threads", response_model=Keksdose.AssistantThreadsResponse)
    async def list_threads(session: None = Depends(_session), user: None = Depends(_user)) -> Any: ...

    @router.get("/threads/{thread_id}", response_model=Keksdose.AssistantThreadDetail)
    async def read_thread(
        thread_id: uuid.UUID, locale: str = "en", session: None = Depends(_session), user: None = Depends(_user)
    ) -> Any: ...

    @router.post("/ask", response_model=Keksdose.AssistantAskResponse, status_code=status.HTTP_201_CREATED)
    async def ask(
        payload: Keksdose.AssistantAsk,
        thread_id: uuid.UUID | None = None,
        session: None = Depends(_session),
        user: None = Depends(_user),
    ) -> Any:
        """Ask a question — in a new conversation, or continuing ``thread_id``.

        A demo session is deliberately NOT refused here, unlike the support chat.
        """

    @router.delete("/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_thread(
        thread_id: uuid.UUID, session: None = Depends(_session), user: None = Depends(_user)
    ) -> None:
        """Drop a conversation. Present because these transcripts are readable by an
        operator: a surface somebody cannot clear is one they will simply stop using."""

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return app


class Port:
    """keksdose's port: the kit's models, subclassed under keksdose's names and descriptions."""

    class AssistantLink(AssistantLink):
        """Where an answer points. Resolved server-side from the stored corpus id, so a
        screen that has been renamed since simply stops offering a button."""

    class AssistantMessageOut(AssistantMessageOut):
        id: uuid.UUID
        link: Port.AssistantLink | None = None
        tools_used: list[str] = Field(default=[])

    class AssistantThreadRow(AssistantThreadRow):
        id: uuid.UUID

    class AssistantThreadDetail(AssistantThreadDetail):
        id: uuid.UUID
        messages: list[Port.AssistantMessageOut]

    class AssistantStatus(AssistantStatusBase):
        """What the client needs before it offers the feature at all."""

        data_opt_in: bool = False
        data_remaining: int = -1

    class AssistantThreadsResponse(AssistantThreadsResponse):
        """Just the list."""

        threads: list[Port.AssistantThreadRow]

    class AssistantAsk(AssistantAsk):
        locale: str = Field(default="en", max_length=8)

    class AssistantAskResponse(AssistantAskResponse):
        thread: Port.AssistantThreadRow
        question: Port.AssistantMessageOut
        answer: Port.AssistantMessageOut


#: What keksdose hands the kit, beside its dependencies.
KEKSDOSE_WIRE = AssistantWire(
    ask_body=Port.AssistantAsk,
    link=Port.AssistantLink,
    message=Port.AssistantMessageOut,
    thread=Port.AssistantThreadRow,
    detail=Port.AssistantThreadDetail,
    threads=Port.AssistantThreadsResponse,
    ask=Port.AssistantAskResponse,
    status=Port.AssistantStatus,
)
KEKSDOSE_OPERATIONS = AssistantOperations(
    status=AssistantOperation(
        "status_endpoint",
        "Whether to offer the feature, and how many questions are left today.\n\n"
        "The ONE route that answers while the assistant is off — with ``enabled: false``,\n"
        "so the client can hide the entry point instead of showing a door that 404s.",
    ),
    list_threads=AssistantOperation("list_threads"),
    read_thread=AssistantOperation("read_thread"),
    ask=AssistantOperation(
        "ask",
        "Ask a question — in a new conversation, or continuing ``thread_id``.\n\n"
        "A demo session is deliberately NOT refused here, unlike the support chat.",
    ),
    delete_thread=AssistantOperation(
        "delete_thread",
        "Drop a conversation. Present because these transcripts are readable by an\n"
        "operator: a surface somebody cannot clear is one they will simply stop using.",
    ),
)


def _consent_router() -> APIRouter:
    """keksdose's own route beside the kit's: no prefix and no tags, it takes the kit's."""
    router = APIRouter()

    @router.put("/data-consent", response_model=Port.AssistantStatus)
    async def set_data_consent(
        payload: Keksdose.AssistantDataConsent, session: None = Depends(_session), user: None = Depends(_user)
    ) -> Any:
        """*"May the assistant look at my own figures?"* — the third gate (live #300 rework)."""

    return router


def _refuse_lapsed() -> None: ...


def _toolkit() -> Any:
    return lambda body: Toolkit.granted([], DataAccess(False, "opted_out"), body.locale)


def _keksdoses_port() -> FastAPI:
    deps = AssistantDeps(
        service=_service,
        user=_user,
        toolkit=_toolkit,
        status_extra=lambda: {},
        ask_guards=(_refuse_lapsed,),
        wire=KEKSDOSE_WIRE,
        locale_max_length=None,
        operations=KEKSDOSE_OPERATIONS,
        after_status=_consent_router(),
    )
    app = FastAPI()
    mount(app, assistant_router(deps), prefix="/api/v1")
    return app


def test_keksdoses_document_is_unchanged_by_taking_the_kits_routes() -> None:
    """keksdose's operation ids, summaries and descriptions, ``/data-consent`` between
    ``/status`` and ``/threads``, its status without ``ai``, its link's description and its
    ask's ``locale`` of 8: its OpenAPI, and so its generated client types, stay as they are."""
    port = _keksdoses_port().openapi()
    paths = port["paths"]
    assert list(paths) == [
        "/api/v1/assistant/status",
        "/api/v1/assistant/data-consent",
        "/api/v1/assistant/threads",
        "/api/v1/assistant/threads/{thread_id}",
        "/api/v1/assistant/ask",
    ]
    assert [operation["operationId"] for path in paths.values() for operation in path.values()] == [
        "status_endpoint_api_v1_assistant_status_get",
        "set_data_consent_api_v1_assistant_data_consent_put",
        "list_threads_api_v1_assistant_threads_get",
        "read_thread_api_v1_assistant_threads__thread_id__get",
        "delete_thread_api_v1_assistant_threads__thread_id__delete",
        "ask_api_v1_assistant_ask_post",
    ]
    schemas = port["components"]["schemas"]
    assert "ai" not in schemas["AssistantStatus"]["properties"]
    assert schemas["AssistantLink"]["description"].startswith("Where an answer points. Resolved server-side")
    assert schemas["AssistantAsk"]["properties"]["locale"]["maxLength"] == 8
    assert paths["/api/v1/assistant/data-consent"]["put"]["tags"] == ["assistant"]
    assert json.dumps(port, indent=2) == json.dumps(_keksdoses_own_app().openapi(), indent=2)
