"""The assistant's routes as one router factory: ``assistant_router(AssistantDeps(...))``.

Layer 2, behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``); keksdose
``adapters/api/assistant_router.py`` and kastlan's, which agree on the five routes. The app
passes its dependencies — the service on the request's session, the signed-in account, and,
for ``POST /ask``, the tools its gate grants — and mounts the router as its own::

    router = assistant_router(AssistantDeps(
        service=assistant_service, user=assistant_user,
        toolkit=assistant_toolkit,          # keksdose: its report tools on the active budget
        ask_guards=(refuse_lapsed,),        # asking is billed AI; reading and deleting are not
        status_extra=assistant_data_status, # keksdose's data_* fields
    ))
    mount(app, router, prefix="/api/v1")
    install_contract_error_handlers(app)

* ``GET /assistant/status`` — the one route that answers while the assistant is off.
* ``GET /assistant/threads`` — ``{threads: [...]}``, the latest first.
* ``GET /assistant/threads/{thread_id}?locale=`` — the conversation with its messages.
* ``POST /assistant/ask?thread_id=`` — 201 ``{thread, question, answer}``.
* ``DELETE /assistant/threads/{thread_id}`` — 204.

Every route but the status refuses while the switch is off (404). **The guards run first**,
on every route (kastlan's ``require_staff`` can be the ``user`` dependency itself); the account
is the session's own, no route takes a user id. The kit never commits. An app's own routes on
the same prefix (keksdose's ``PUT /assistant/data-consent``) stay the app's.

**``POST /ask`` answers in keksdose's order** (0.35): the sign-in (401), the body (422), the
switch (404), then the ``ask_guards`` (the billing gate's 402) and the app's ``toolkit`` — so a
switched-off install still tells an anonymous caller to sign in, and a malformed body that it
is one. (A malformed body is reported once every dependency has run, as FastAPI does: the ask
guards and the toolkit's dependency, which do not read it, run for one too, so a lapsed
account's malformed ask is the billing gate's 402.) A toolkit that needs the question itself
(keksdose's tools write their headlines in the ask's ``locale``) answers a function of the
validated body rather than depending on the body: FastAPI validates a body once per dependency
that reads it, and a malformed one would list each of its errors that many times.

**The document is the app's to keep** (0.35): ``deps.operations`` names and describes the five
routes (the endpoints carry no docstring, so a ``description`` of ``None`` is none), and
``deps.after_status`` puts the app's own routes right after ``GET /status``, where keksdose's
``PUT /data-consent`` sat in its document. keksdose's, its document unchanged::

    assistant_router(AssistantDeps(
        ...,
        operations=AssistantOperations(
            status=AssistantOperation("status_endpoint", STATUS_DESCRIPTION),
            list_threads=AssistantOperation("list_threads"),
            read_thread=AssistantOperation("read_thread"),
            ask=AssistantOperation("ask", ASK_DESCRIPTION),
            delete_thread=AssistantOperation("delete_thread", DELETE_DESCRIPTION),
        ),
        after_status=consent_router,  # PUT /data-consent, no prefix and no tags of its own
    ))

No ``from __future__ import annotations`` here, on purpose: the parameters name the factory's
locals (``deps.thread_id_type``), which FastAPI cannot resolve from a string.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, cast

from eifi1_server_kit.assistant.schemas import AssistantAsk, AssistantStatusBase, AssistantWire
from eifi1_server_kit.assistant.service import AssistantService, AssistantUser
from eifi1_server_kit.assistant.tools import NO_TOOLS, Toolkit

try:
    from fastapi import APIRouter, Depends, Query, status

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.assistant.router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["AssistantDeps", "AssistantOperation", "AssistantOperations", "assistant_router"]


def _no_tools() -> Toolkit[Any]:
    return NO_TOOLS


def _no_extra() -> Mapping[str, Any]:
    return {}


@dataclass(frozen=True, slots=True)
class AssistantOperation:
    """One route in the app's OpenAPI document (0.35): ``name`` is the endpoint's name — its
    operation id (``<name>_<path>_<method>``) and summary — and ``description`` the operation's
    (``None``: none)."""

    name: str
    description: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantOperations:
    """The five routes' :class:`AssistantOperation` s (0.35): the kit's by default; keksdose's
    are its own endpoints' names, its docstrings their descriptions."""

    status: AssistantOperation = AssistantOperation(
        "assistant_status", "Whether to offer the feature, and how many questions are left today."
    )
    list_threads: AssistantOperation = AssistantOperation(
        "list_assistant_threads", "The caller's conversations, the latest first."
    )
    read_thread: AssistantOperation = AssistantOperation(
        "read_assistant_thread", "One conversation with its messages; links in ``locale``."
    )
    ask: AssistantOperation = AssistantOperation(
        "ask_assistant", "Ask in a new conversation, or continue ``thread_id``."
    )
    delete_thread: AssistantOperation = AssistantOperation(
        "delete_assistant_thread", "Drop a conversation and its messages; the ledger keeps what it cost."
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantDeps:
    """What an app hands :func:`assistant_router`."""

    #: The app's dependency answering an
    #: :class:`~eifi1_server_kit.assistant.service.AssistantService` on the request's session.
    service: Callable[..., Any]
    #: The app's dependency answering the signed-in account as an
    #: :class:`~eifi1_server_kit.assistant.service.AssistantUser`.
    user: Callable[..., Any]
    #: ``POST /ask``'s tools: the app's dependency answering a
    #: :class:`~eifi1_server_kit.assistant.tools.Toolkit` (its gate's grant, or none with the
    #: reason) — or, when the tools need the question (0.35; keksdose's headlines are in the
    #: ask's ``locale``), a function of the validated body (a ``wire.ask_body``) answering one,
    #: called once the switch and the ask guards have let the question through. None by default.
    toolkit: Callable[..., Any] = _no_tools
    #: The app's dependency answering its own status fields, ``{name: value}`` (a field that
    #: answers only while the feature is offered asks ``service.offered(user)``, 0.35).
    status_extra: Callable[..., Any] = _no_extra
    #: Run before anything else on every route: the app's limiter, its CSRF check.
    guards: Sequence[Callable[..., Any]] = ()
    #: Run on ``POST /ask`` only, after the switch: the billing gate (asking is billed AI;
    #: a lapsed account still reads and deletes its conversations).
    ask_guards: Sequence[Callable[..., Any]] = ()
    #: The conversations' id: keksdose's ``uuid.UUID``, kastlan's ``int``.
    thread_id_type: type[uuid.UUID] | type[int] = uuid.UUID
    #: The models answered with, also handed to the service by the app; ``wire.ask_body`` is the
    #: body ``POST /ask`` reads.
    wire: AssistantWire = field(default_factory=AssistantWire)
    #: The longest ``?locale=`` ``GET /threads/{id}`` takes (0.35): 10, a longer one a 422;
    #: ``None`` takes any (keksdose's: the links fall back to the corpus's default language).
    locale_max_length: int | None = 10
    #: The routes' names and descriptions in the OpenAPI document (0.35): the kit's by default.
    operations: AssistantOperations = field(default_factory=AssistantOperations)
    #: The app's own routes right after ``GET /status`` in the document (0.35; keksdose's
    #: ``PUT /data-consent``): a router with no prefix and no tags of its own, included as the
    #: kit's routes are — under its prefix and tags, behind ``guards``. None by default.
    after_status: APIRouter | None = None


def _then(asked: Callable[..., Any], guard: Callable[..., Any]) -> Callable[..., Any]:
    """The ask's body once ``asked`` has answered it and ``guard`` has run: a guard after the
    switch, without reading the body a second time."""

    async def guarded(body: Annotated[AssistantAsk, Depends(asked)], _: Annotated[Any, Depends(guard)]) -> AssistantAsk:
        return body

    return guarded


def assistant_router(
    deps: AssistantDeps, *, prefix: str = "/assistant", tags: Sequence[str] = ("assistant",)
) -> APIRouter:
    """The five routes on ``DeferredRouter(prefix=prefix, tags=tags)``, ``deps.guards`` its
    dependencies (with ``deps.after_status`` included the ordinary way, and so built at once)."""

    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(guard) for guard in deps.guards])
    Service = Annotated[AssistantService, Depends(deps.service)]  # noqa: N806 — a type alias
    User = Annotated[AssistantUser, Depends(deps.user)]  # noqa: N806
    thread_id_type = deps.thread_id_type
    wire = deps.wire
    ask_body = wire.ask_body
    operations = deps.operations
    Locale = Annotated[str, Query(max_length=deps.locale_max_length)]  # noqa: N806 — a type alias

    async def asked(
        payload: ask_body,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,  # resolved before the body: an anonymous ask is a 401 whatever the switch says
    ) -> AssistantAsk:
        # Called only for a valid body, so a malformed one is a 422 whatever the switch says too.
        service.require_enabled()
        return cast("AssistantAsk", payload)

    gate = asked
    for guard in deps.ask_guards:
        gate = _then(gate, guard)
    Asked = Annotated[AssistantAsk, Depends(gate)]  # noqa: N806 — a type alias

    @router.get(
        "/status",
        response_model=wire.status,
        name=operations.status.name,
        description=operations.status.description,
    )
    async def assistant_status(
        service: Service,
        user: User,
        extra: Annotated[Mapping[str, Any], Depends(deps.status_extra)],
    ) -> AssistantStatusBase:
        return await service.status(user, **extra)

    if deps.after_status is not None:
        router.include_router(deps.after_status)

    @router.get(
        "/threads",
        response_model=wire.threads,
        name=operations.list_threads.name,
        description=operations.list_threads.description,
    )
    async def list_assistant_threads(service: Service, user: User) -> Any:
        return wire.threads(threads=[service.thread_out(thread) for thread in await service.threads(user)])

    @router.get(
        "/threads/{thread_id}",
        response_model=wire.detail,
        name=operations.read_thread.name,
        description=operations.read_thread.description,
    )
    async def read_assistant_thread(
        thread_id: thread_id_type,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,
        locale: Locale = "en",
    ) -> Any:
        thread = await service.thread(user, thread_id)
        return service.detail_out(thread, await service.messages(thread), locale, user.roles)

    @router.post(
        "/ask",
        response_model=wire.ask,
        status_code=status.HTTP_201_CREATED,
        name=operations.ask.name,
        description=operations.ask.description,
    )
    async def ask_assistant(
        body: Asked,
        service: Service,
        user: User,
        toolkit: Annotated[Any, Depends(deps.toolkit)],
        thread_id: thread_id_type | None = None,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
    ) -> Any:
        granted: Toolkit[Any] = toolkit if isinstance(toolkit, Toolkit) else toolkit(body)
        result = await service.ask(
            user, question=body.question, locale=body.locale, thread_id=thread_id, toolkit=granted
        )
        return service.ask_out(result, body.locale, user.roles)

    @router.delete(
        "/threads/{thread_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        name=operations.delete_thread.name,
        description=operations.delete_thread.description,
    )
    async def delete_assistant_thread(
        thread_id: thread_id_type,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,
    ) -> None:
        await service.delete_thread(user, thread_id)

    return router
