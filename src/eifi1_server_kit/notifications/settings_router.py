"""The notification settings and the one-click unsubscribe as one router factory (0.34).

Round B of the kit inventory, behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``).
keksdose (``adapters/api/notifications_router.py``), Kurvenschmiede (its
``notifications_router.py``) and kastlan (``notification_settings_router.py``) wrote the same four
routes (notifications §3.2, §3.6, §3.8)::

    router = notification_settings_router(NotificationSettingsDeps(
        store=switch_store,                     # SqlNotificationSwitchStore on the request's session
        current_user_id=current_user_id,
        types=account_types,                    # the account's registry: TYPES.receivable(...)
        body=NotificationSettingsPatch,         # the app's NotificationSettingsUpdate, registry set
        secret=lambda: get_settings().unsubscribe_secret,
        guards=(not_in_the_demo("notification settings"),),
        client_address=caller_address(get_settings, edge_header="x-app-edge"),
    ))
    mount(app, router, prefix="/api/v1")
    install_contract_error_handlers(app)

* ``GET /notifications/settings`` → every type the account can receive, each switch as it applies
  (``response``, :class:`~eifi1_server_kit.notifications.NotificationSettingsResponse` or the
  app's with its knobs);
* ``PATCH /notifications/settings`` → the settings rule (§6.1): a type or a switch left out
  keeps, ``null`` resets it, ``types: null`` (and ``digest_cadence: null`` where the body has
  it) a 422 before anything is written; the answer is the whole resource. An app with knobs of
  its own beside ``types`` (keksdose's quiet hours, digest and threshold) passes ``knobs``, the
  dependency answering a :class:`NotificationKnobStore`, and its ``body`` and ``response``;
* ``POST /notifications/unsubscribe/{token}`` and ``…/{token}/all`` → :class:`~.switches.Unsubscribed`.
  **No account and no cookie**: the signed token is the whole request — RFC 8058's one-click
  POST comes cold from a mail client, and the signed-out ``/unsubscribe`` page's two buttons
  call the same. A valid token is a 200 whatever it changed; a bad one, or no secret, 400
  ``unsubscribe_invalid``. **No GET**: a link scanner fetches every URL in a mail. Limited per
  caller, like every public door: a full window is the kit's 429, ``{"detail": …}`` naming the
  wait and a ``Retry-After`` (:func:`~eifi1_server_kit.limiter.charge`).

**Whose window** (0.34.1): the app's, where it passes ``unsubscribe_window`` — read per request,
so it lives with the app's other limits and its test seam empties it with them::

    unsubscribe_window=lambda request: request.app.state.auth_limiters.unsubscribe,

Without it, the router's own (``unsubscribe_limit``, keksdose's 20 a minute): one per router,
so per process for an app that builds its routers at import, and no test can empty it.

``guards`` run first on the two settings routes (the demo refusal: Kurvenschmiede refuses a demo
the GET too; the CSRF check); ``unsubscribe_guards`` on the two public ones. The account is the
session's own; the kit never commits.

No ``from __future__ import annotations`` here, on purpose: the parameters'
``Depends(deps.store)`` and the body's type name the factory's locals, which FastAPI cannot
resolve from a string.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

from eifi1_server_kit.auth.limits import Budget
from eifi1_server_kit.limiter import UNKNOWN_CLIENT, SlidingWindowRateLimiter, charge
from eifi1_server_kit.notifications.registry import NotificationTypes
from eifi1_server_kit.notifications.resource import (
    SETTINGS_NOT_NULLABLE,
    SETTINGS_SKIP,
    NotificationSettingsResponse,
    NotificationSettingsUpdate,
)
from eifi1_server_kit.notifications.switches import (
    NotificationSwitches,
    NotificationSwitchStore,
    Unsubscribed,
    UnsubscribeSecret,
)
from eifi1_server_kit.settings import apply_patch

try:
    from fastapi import APIRouter, Depends, Request

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.notifications.settings_router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = [
    "UNSUBSCRIBE_LIMIT",
    "NotificationKnobStore",
    "NotificationSettingsDeps",
    "notification_settings_router",
]

#: The one-click unsubscribes one caller may send: keksdose's 20 a minute (a mail client sends
#: one per click, the page one per button).
UNSUBSCRIBE_LIMIT = Budget(20, 60)


class NotificationKnobStore(Protocol):
    """The app's own settings beside ``types`` (keksdose's quiet hours, digest cadence and
    low-balance threshold), on the request's session."""

    async def read(self, user_id: int) -> Mapping[str, object]:
        """The knobs as the response names them; ``{}`` for an account that never saved any (the
        response model's defaults answer)."""
        ...

    async def write(self, user_id: int, updates: Mapping[str, object]) -> None:
        """Write the fields the ``PATCH`` sent (``None`` clears a nullable one); flushes."""
        ...


def _peer(request: Request) -> str:
    return request.client.host if request.client else UNKNOWN_CLIENT


def _throttled(seconds: int) -> str:
    """The 429's sentence: the wait ``Retry-After`` says, in words (0.34.1)."""
    return f"Too many unsubscribe requests — please try again in {seconds} seconds."


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationSettingsDeps:
    """What an app hands :func:`notification_settings_router`."""

    #: The app's dependency answering a
    #: :class:`~eifi1_server_kit.notifications.switches.NotificationSwitchStore` on the request's session.
    store: Callable[..., Any]
    #: The app's dependency answering the signed-in account's id.
    current_user_id: Callable[..., Any]
    #: The app's dependency answering the account's registry
    #: (:meth:`~eifi1_server_kit.notifications.NotificationTypes.receivable`): its ``GET`` lists
    #: these, and a ``PATCH`` naming another is a 422.
    types: Callable[..., Any]
    #: The ``PATCH`` body: the app's :class:`~eifi1_server_kit.notifications.NotificationSettingsUpdate`
    #: subclass with its ``registry`` set — the app's whole registry, which the unsubscribe reads too.
    body: type[NotificationSettingsUpdate]
    #: The app's dedicated unsubscribe secret, read at every call (a test that sets it is heard).
    secret: Callable[[], UnsubscribeSecret]
    #: The answer of both settings routes: ``types``, and the knobs where the app has them.
    response: type[NotificationSettingsResponse] = NotificationSettingsResponse
    #: The app's dependency answering its :class:`NotificationKnobStore`, for knobs beside ``types``.
    knobs: Callable[..., Any] | None = None
    #: The store the unsubscribe writes through, where it differs (kastlan's system session,
    #: keksdose's RLS bypass for an account nobody signed in as); ``None``: ``store``.
    unsubscribe_store: Callable[..., Any] | None = None
    #: Run first on the two settings routes: the demo refusal, the CSRF check.
    guards: Sequence[Callable[..., Any]] = ()
    #: Run first on the two unsubscribe routes, after the kit's own window.
    unsubscribe_guards: Sequence[Callable[..., Any]] = ()
    #: The router's own window on each caller's unsubscribes, built with the router; ``None``
    #: turns it off. Not read when ``unsubscribe_window`` is given.
    unsubscribe_limit: Budget | None = UNSUBSCRIBE_LIMIT
    #: The app's window on each caller's unsubscribes, read per request (0.34.1): one it built
    #: with its other limits, on ``app.state``, so its test seam empties it with them —
    #: ``lambda request: request.app.state.auth_limiters.unsubscribe``. An answer of ``None``
    #: charges nothing. ``None`` here: the router's own, from ``unsubscribe_limit``.
    unsubscribe_window: Callable[[Request], SlidingWindowRateLimiter | None] | None = None
    #: The 429's sentence, or a function of the seconds ``Retry-After`` says (0.34.1): the kit's
    #: names the wait.
    unsubscribe_throttled: str | Callable[[int], str] = _throttled
    #: The caller's address for that window (:func:`~eifi1_server_kit.limiter.caller_address`
    #: behind a proxy); the TCP peer by default.
    client_address: Callable[[Request], str] = _peer


def notification_settings_router(
    deps: NotificationSettingsDeps, *, prefix: str = "/notifications", tags: Sequence[str] = ("notifications",)
) -> APIRouter:
    """``GET`` and ``PATCH /settings``, ``POST /unsubscribe/{token}`` and ``…/all`` on
    ``DeferredRouter(prefix=prefix, tags=tags)``. A :class:`TypeError` for a ``body`` whose
    ``registry`` is unset, and a :class:`ValueError` for a body with fields of its own beside
    ``types`` but no ``knobs`` to write them, both when the router is built."""
    registry = deps.body.registry
    if registry is None:
        raise TypeError(f"{deps.body.__name__}.registry is unset: set it to the app's NotificationTypes")
    own = set(deps.body.model_fields) - set(SETTINGS_SKIP)
    if own and deps.knobs is None:
        raise ValueError(f"{deps.body.__name__} has fields beside types ({', '.join(sorted(own))}): pass knobs")
    not_nullable = tuple(name for name in SETTINGS_NOT_NULLABLE if name in deps.body.model_fields)
    body_model = deps.body
    response_model = deps.response
    app_window = deps.unsubscribe_window
    own_limit = deps.unsubscribe_limit if app_window is None else None
    own_window = own_limit.limiter(time.monotonic) if own_limit is not None else None
    settings_guards = [Depends(guard) for guard in deps.guards]

    def limit(request: Request) -> None:
        window = app_window(request) if app_window is not None else own_window
        if window is not None:
            charge(window, deps.client_address(request), deps.unsubscribe_throttled)

    unsubscribe_guards = [Depends(limit), *(Depends(guard) for guard in deps.unsubscribe_guards)]
    router = DeferredRouter(prefix=prefix, tags=list(tags))

    async def no_knobs() -> None:
        return None

    knobs_dependency = deps.knobs or no_knobs

    @router.get("/settings", response_model=response_model, dependencies=settings_guards)
    async def read_notification_settings(
        user_id: Annotated[int, Depends(deps.current_user_id)],
        types: Annotated[NotificationTypes, Depends(deps.types)],
        store: Annotated[NotificationSwitchStore, Depends(deps.store)],
        knobs: Annotated[NotificationKnobStore | None, Depends(knobs_dependency)],
    ) -> NotificationSettingsResponse:
        """Every type the account can receive, each switch as it applies (an unset one as its
        default), and the app's knobs."""
        switches = await NotificationSwitches(store, registry).switches(user_id, types)
        values = dict(await knobs.read(user_id)) if knobs is not None else {}
        return response_model(types=switches, **values)

    @router.patch("/settings", response_model=response_model, dependencies=settings_guards)
    async def update_notification_settings(
        payload: body_model,  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        user_id: Annotated[int, Depends(deps.current_user_id)],
        types: Annotated[NotificationTypes, Depends(deps.types)],
        store: Annotated[NotificationSwitchStore, Depends(deps.store)],
        knobs: Annotated[NotificationKnobStore | None, Depends(knobs_dependency)],
    ) -> NotificationSettingsResponse:
        """The switches and knobs the body names; the whole resource back (§3.2 rule 5)."""
        body: NotificationSettingsUpdate = payload
        updates: dict[str, object] = {}
        # Rule 3 for every field, before anything is written; `types` is the switches' own.
        apply_patch(updates if knobs is not None else None, body, not_nullable=not_nullable, skip=SETTINGS_SKIP)
        switches = await NotificationSwitches(store, registry).update(user_id, types, body.types)
        if knobs is not None:
            if updates:
                await knobs.write(user_id, updates)
            values = dict(await knobs.read(user_id))
        else:
            values = {}
        return response_model(types=switches, **values)

    unsubscribe_store = deps.unsubscribe_store or deps.store

    @router.post(
        "/unsubscribe/{token}",
        response_model=Unsubscribed,
        dependencies=unsubscribe_guards,
        responses={400: {"description": "Invalid link (`unsubscribe_invalid`)"}},
    )
    async def unsubscribe(
        token: str, store: Annotated[NotificationSwitchStore, Depends(unsubscribe_store)]
    ) -> Unsubscribed:
        """The token's type's e-mail off: a mail client's one-click POST (its
        ``List-Unsubscribe=One-Click`` body is not read) or the page's "Stop these e-mails"."""
        return await NotificationSwitches(store, registry).unsubscribe(deps.secret(), token)

    @router.post(
        "/unsubscribe/{token}/all",
        response_model=Unsubscribed,
        dependencies=unsubscribe_guards,
        responses={400: {"description": "Invalid link (`unsubscribe_invalid`)"}},
    )
    async def unsubscribe_all(
        token: str, store: Annotated[NotificationSwitchStore, Depends(unsubscribe_store)]
    ) -> Unsubscribed:
        """Every notification e-mail of the token's account off: the page's second button."""
        return await NotificationSwitches(store, registry).unsubscribe(deps.secret(), token, every=True)

    return router
