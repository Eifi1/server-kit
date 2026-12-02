"""``POST /auth/demo-session`` as a router factory (0.34): start a demo (landing-demo §5.1).

Round B of the kit inventory, behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``).
keksdose's and kastlan's ``auth_router.demo_session`` and Kurvenschmiede's ``demo_router`` were the
same route: the kit's :class:`~eifi1_server_kit.demo.DemoGate` in §5.1's order, the mint, one
session on the account layer that ends with the account (``AccountService.start_session``), and the
token back — no refresh token: a throwaway account gets no second credential (§5.3)::

    router = demo_session_router(DemoSessionDeps(
        accounts=demo_accounts,           # SqlDemoAccounts on the request's session
        locale=language_of,               # the visitor's language as the account stores it
        client_address=caller_address(get_settings, edge_header="x-app-edge"),
        token_model=TokenResponse[MyUserResponse], me_model=MyUserResponse,
    ))
    mount(app, router, prefix="/api/v1")
    app.state.demo_gate = DemoGate(get_settings())
    install_account_layer(app, auth_deps)  # the session is started on the app's account layer

``201`` with the app's token model (``refresh_token`` ``null``, ``expires_at`` the account's end) —
any pydantic model with the answer's fields, the kit's ``TokenResponse[...]`` or one the app writes
out (Kurvenschmiede's, for its frontend's mirror test), as ``me_model`` is any for the ``user`` in it;
the gate's refusals are its :class:`~eifi1_server_kit.demo.DemoError` (404 ``demo_disabled``, 429
``demo_rate_limited`` with ``Retry-After``, 429 ``demo_capacity``, 503 ``demo_not_ready``). The
caller's address is the window's key: counted from the right of ``X-Forwarded-For``
(:func:`~eifi1_server_kit.limiter.caller_address`), or a script is a fresh window per request.

No ``from __future__ import annotations`` here, on purpose: the parameters' types are the
factory's locals, which FastAPI cannot resolve from a string.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from eifi1_server_kit.auth.schemas import TokenResponse, UserResponse
from eifi1_server_kit.auth.service import AccountService
from eifi1_server_kit.clock import Clock, utc_now
from eifi1_server_kit.demo import DemoAccounts, DemoGate, demo_expires_at
from eifi1_server_kit.limiter import UNKNOWN_CLIENT

try:
    from fastapi import APIRouter, Depends, Request, status

    from eifi1_server_kit.app_routes import DeferredRouter
    from eifi1_server_kit.auth.router import app_account_service
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.demo.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["DEMO_SESSION_PATH", "DemoSessionDeps", "DemoSessionRequest", "app_demo_gate", "demo_session_router"]

logger = logging.getLogger("eifi1_server_kit.demo")

#: The route, under the router's prefix (``/auth``): ``POST /api/v1/auth/demo-session``.
DEMO_SESSION_PATH = "/demo-session"
#: The longest user agent a session row keeps.
_DEVICE_LENGTH = 255
#: What the route writes into ``token_model``: a model without one of them would drop it.
_ANSWER_FIELDS = ("access_token", "expires_at", "refresh_token", "user")


class DemoSessionRequest(BaseModel):
    """The visitor's language, so the demo opens in it (a demo's later pick stays on its device:
    it is never written to the account). An empty body, or none, is the app's default."""

    model_config = ConfigDict(extra="forbid")

    locale: str | None = Field(default=None, max_length=16)


def app_demo_gate(request: Request) -> DemoGate:
    """The app's one :class:`~eifi1_server_kit.demo.DemoGate`, built in ``create_app`` on
    ``app.state.demo_gate`` (Kurvenschmiede's and kastlan's place): its per-IP window lives as
    long as the app."""
    gate: DemoGate = request.app.state.demo_gate
    return gate


def _peer(request: Request) -> str:
    return request.client.host if request.client else UNKNOWN_CLIENT


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoSessionDeps:
    """What an app hands :func:`demo_session_router`."""

    #: The app's dependency answering its :class:`~eifi1_server_kit.demo.DemoAccounts` on the
    #: request's session (on ``[sql]``, :class:`~eifi1_server_kit.demo.sql.SqlDemoAccounts`).
    accounts: Callable[..., Any]
    #: The visitor's ``locale`` (or ``None``) as the account stores it: the app's languages, its
    #: fallback for anything else (Kurvenschmiede's ``language_of``).
    locale: Callable[[str | None], str]
    #: The app's dependency answering its gate; ``app.state.demo_gate`` by default.
    gate: Callable[..., Any] = app_demo_gate
    #: The account layer's service on the request's stores; the import-time placeholder
    #: :func:`~eifi1_server_kit.auth.router.app_account_service` by default, which
    #: ``install_account_layer`` binds.
    service: Callable[..., Any] = app_account_service
    #: The caller's address for the gate's window: the TCP peer by default, the kit's
    #: ``caller_address`` behind a proxy.
    client_address: Callable[[Request], str] = _peer
    #: The answer: the app's ``TokenResponse[...]``, as its account routes answer a session, or
    #: its own model with the same fields (0.34.1: any ``BaseModel``, so a model the app writes
    #: out type-checks; one without ``access_token``, ``refresh_token``, ``user`` or
    #: ``expires_at`` is a :class:`TypeError` when the router is built).
    token_model: type[BaseModel] = TokenResponse
    #: The ``user`` in it: the app's ``UserResponse``, as ``AuthDeps.me_model``, or its own model
    #: (0.34.1: any ``BaseModel``), read from the account row.
    me_model: type[BaseModel] = UserResponse
    #: Awaited after the session started, with the request and the account: keksdose's "Demo
    #: started" event. Its failure is the start's.
    started: Callable[[Request, Any], Awaitable[object]] | None = None
    #: The gate's instant: the account's ``created_at``, so the stale cutoff, the account's end
    #: and the token's ``exp`` are one instant (kastlan passes its own clock).
    now: Clock = utc_now


def demo_session_router(
    deps: DemoSessionDeps, *, prefix: str = "/auth", tags: tuple[str, ...] = ("auth",)
) -> APIRouter:
    """``POST /demo-session`` on ``DeferredRouter(prefix=prefix, tags=tags)``; a
    :class:`TypeError` for a ``token_model`` without the answer's fields."""
    token_model = deps.token_model
    if missing := [name for name in _ANSWER_FIELDS if name not in token_model.model_fields]:
        raise TypeError(f"{token_model.__name__} has no {', '.join(missing)}: the demo's answer writes them")
    router = DeferredRouter(prefix=prefix, tags=list(tags))

    @router.post(DEMO_SESSION_PATH, response_model=token_model, status_code=status.HTTP_201_CREATED)
    async def start_demo(
        request: Request,
        gate: Annotated[DemoGate, Depends(deps.gate)],
        accounts: Annotated[DemoAccounts, Depends(deps.accounts)],
        service: Annotated[AccountService[Any, Any, Any], Depends(deps.service)],
        payload: DemoSessionRequest | None = None,
    ) -> BaseModel:
        """A demo account and its token, until the account's end (§5.1, §5.3). Anonymous on
        purpose: a visitor tries the app before an invitation, and every request after this one
        runs signed in as the throwaway account."""
        address = deps.client_address(request)
        admission = await gate.admit(
            address, reap=accounts.reap, count_live=accounts.count_live, is_ready=accounts.is_ready, now=deps.now()
        )
        user = await accounts.mint(created_at=admission.now, locale=deps.locale(payload.locale if payload else None))
        agent = request.headers.get("user-agent")
        started = await service.start_session(
            user,
            expires_at=demo_expires_at(admission.now, gate.settings),
            ip=address,
            device=agent[:_DEVICE_LENGTH] if agent else None,
        )
        if deps.started is not None:
            await deps.started(request, user)
        logger.info("demo started (%d stale reaped)", admission.reaped)
        me = await service.me(user, deps.me_model)
        return token_model.model_validate(
            {"access_token": started.access_token, "refresh_token": None, "user": me, "expires_at": started.expires_at}
        )

    return router
