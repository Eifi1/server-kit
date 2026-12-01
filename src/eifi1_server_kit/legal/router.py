"""The legal change's routes as router factories (0.34): the in-app list and the admin's send.

Round B of the kit inventory, behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``).
keksdose, Kurvenschmiede and kastlan each wrote ``GET /legal/changes`` in three lines over their
record; keksdose's admin had the change's standing and its batch. The app hands over its
:class:`~eifi1_server_kit.legal.service.LegalChanges` and mounts the routers as its own::

    mount(app, legal_router(LEGAL), prefix="/api/v1")
    mount(app, legal_admin_router(LegalAdminDeps(legal=LEGAL, store=legal_store, guards=(require_admin,))),
          prefix="/api/v1")
    install_contract_error_handlers(app)

* ``GET /legal/changes`` (:data:`~eifi1_server_kit.legal.LEGAL_CHANGES_PATH`) →
  ``[{page, effective, href}]``, what ui-kit's ``LegalChangeNotice`` reads. **Public**: it names
  pages and dates, nothing of a person.
* ``GET /admin/legal-changes`` → :class:`~eifi1_server_kit.legal.service.LegalChangeStanding`
  per change not yet in effect; ``POST /admin/legal-changes/send {key}`` → one batch,
  :class:`~eifi1_server_kit.legal.service.LegalChangeSendResult` (404 ``legal_change_unknown``,
  409 ``legal_change_sending``, 409 for the notice past its ``mail_by``). Behind the app's admin
  guard — **at least one guard**, or the factory refuses to build it (:class:`ValueError`).

The daily send is a job (:meth:`~eifi1_server_kit.legal.service.LegalChanges.send_due`), run by
the app's :class:`~eifi1_server_kit.jobs.JobRegistry` and its one route.

No ``from __future__ import annotations`` here, on purpose: the parameters'
``Depends(deps.store)`` name the factory's locals, which FastAPI cannot resolve from a string.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from eifi1_server_kit.legal import LEGAL_CHANGES_PATH, LegalChangeAnnouncement
from eifi1_server_kit.legal.service import (
    LEGAL_CHANGE_KEY_WIDTH,
    LegalChangeMailStore,
    LegalChanges,
    LegalChangeSendResult,
    LegalChangeStanding,
)

try:
    from fastapi import APIRouter, Depends

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.legal.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["LegalAdminDeps", "LegalChangeSendRequest", "legal_admin_router", "legal_router"]


class LegalChangeSendRequest(BaseModel):
    """``POST /admin/legal-changes/send``'s body: the change to mail, by its key."""

    model_config = ConfigDict(extra="forbid")

    #: ``terms:2026-12-15``.
    key: str = Field(min_length=1, max_length=LEGAL_CHANGE_KEY_WIDTH)


@dataclass(frozen=True, slots=True, kw_only=True)
class LegalAdminDeps:
    """What an app hands :func:`legal_admin_router`."""

    #: The app's record and mailer, built once.
    legal: LegalChanges
    #: The app's dependency answering a
    #: :class:`~eifi1_server_kit.legal.service.LegalChangeMailStore` on the request's session (on
    #: ``[sql]``, :class:`~eifi1_server_kit.legal.sql.SqlLegalChangeMails`).
    store: Callable[..., Any]
    #: The app's admin guard (and its CSRF check, its limiter), run before anything else.
    guards: Sequence[Callable[..., Any]]


def legal_router(legal: LegalChanges, *, tags: Sequence[str] = ("legal",)) -> APIRouter:
    """``GET /legal/changes`` on ``DeferredRouter(tags=tags)``: the changes announced and not
    yet in effect, on the app's day, soonest first. Public."""
    router = DeferredRouter(tags=list(tags))

    @router.get(LEGAL_CHANGES_PATH, response_model=list[LegalChangeAnnouncement])
    def legal_changes() -> list[LegalChangeAnnouncement]:
        """The changes to the terms and the privacy policy announced now, for the in-app notice."""
        return legal.announcements()

    return router


def legal_admin_router(
    deps: LegalAdminDeps, *, prefix: str = "/admin/legal-changes", tags: Sequence[str] = ("admin",)
) -> APIRouter:
    """``GET ""`` and ``POST /send`` on ``DeferredRouter(prefix=prefix, tags=tags)``, with
    ``deps.guards`` as the router's dependencies. A :class:`ValueError` without a guard."""
    if not deps.guards:
        raise ValueError("the admin's legal-change routes need a guard: the app's admin dependency")
    legal = deps.legal
    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(guard) for guard in deps.guards])

    @router.get("", response_model=list[LegalChangeStanding])
    async def legal_change_standing(
        store: Annotated[LegalChangeMailStore, Depends(deps.store)],
    ) -> list[LegalChangeStanding]:
        """Every change not yet in effect: its days, whether it may be mailed today, how far its
        mail has come."""
        return await legal.standing(store)

    @router.post(
        "/send",
        response_model=LegalChangeSendResult,
        responses={
            404: {"description": "No change under this key (`legal_change_unknown`)"},
            409: {"description": "Already being sent (`legal_change_sending`), or past its notice"},
        },
    )
    async def send_legal_change(
        payload: LegalChangeSendRequest,
        store: Annotated[LegalChangeMailStore, Depends(deps.store)],
    ) -> LegalChangeSendResult:
        """One batch of the change's mail to the accounts that have not had it; call again until
        it is ``complete``."""
        return await legal.send(store, payload.key)

    return router
