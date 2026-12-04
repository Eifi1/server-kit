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

__all__ = ["AssistantDeps", "assistant_router"]


def _no_tools() -> Toolkit[Any]:
    return NO_TOOLS


def _no_extra() -> Mapping[str, Any]:
    return {}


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
    #: reason). None by default.
    toolkit: Callable[..., Any] = _no_tools
    #: The app's dependency answering its own status fields, ``{name: value}``.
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


def assistant_router(
    deps: AssistantDeps, *, prefix: str = "/assistant", tags: Sequence[str] = ("assistant",)
) -> APIRouter:
    """The five routes on ``DeferredRouter(prefix=prefix, tags=tags)``, ``deps.guards`` its
    dependencies."""

    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(guard) for guard in deps.guards])
    Service = Annotated[AssistantService, Depends(deps.service)]  # noqa: N806 — a type alias
    User = Annotated[AssistantUser, Depends(deps.user)]  # noqa: N806
    thread_id_type = deps.thread_id_type
    wire = deps.wire
    ask_body = wire.ask_body
    Locale = Annotated[str, Query(max_length=deps.locale_max_length)]  # noqa: N806 — a type alias

    def _enabled(service: Service) -> None:
        service.require_enabled()

    @router.get("/status", response_model=wire.status)
    async def assistant_status(
        service: Service,
        user: User,
        extra: Annotated[Mapping[str, Any], Depends(deps.status_extra)],
    ) -> AssistantStatusBase:
        """Whether to offer the feature, and how many questions are left today."""
        return await service.status(user, **extra)

    @router.get("/threads", response_model=wire.threads)
    async def list_assistant_threads(service: Service, user: User) -> Any:
        """The caller's conversations, the latest first."""
        return wire.threads(threads=[service.thread_out(thread) for thread in await service.threads(user)])

    @router.get("/threads/{thread_id}", response_model=wire.detail)
    async def read_assistant_thread(
        thread_id: thread_id_type,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,
        locale: Locale = "en",
    ) -> Any:
        """One conversation with its messages; links in ``locale``."""
        thread = await service.thread(user, thread_id)
        return service.detail_out(thread, await service.messages(thread), locale, user.roles)

    @router.post(
        "/ask",
        response_model=wire.ask,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_enabled), *(Depends(guard) for guard in deps.ask_guards)],
    )
    async def ask_assistant(
        payload: ask_body,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,
        toolkit: Annotated[Toolkit[Any], Depends(deps.toolkit)],
        thread_id: thread_id_type | None = None,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
    ) -> Any:
        """Ask in a new conversation, or continue ``thread_id``."""
        body = cast("AssistantAsk", payload)
        result = await service.ask(
            user, question=body.question, locale=body.locale, thread_id=thread_id, toolkit=toolkit
        )
        return service.ask_out(result, body.locale, user.roles)

    @router.delete("/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_assistant_thread(
        thread_id: thread_id_type,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        service: Service,
        user: User,
    ) -> None:
        """Drop a conversation and its messages; the ledger keeps what it cost."""
        await service.delete_thread(user, thread_id)

    return router
