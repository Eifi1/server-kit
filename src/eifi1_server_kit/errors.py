"""The kit's refusals as HTTP answers: one call, so no app maps them by hand — or forgets to.

Every refusal the kit raises is a plain exception carrying the contract's status as
``status_code`` (:class:`~eifi1_server_kit.feedback.FeedbackError` 422 / 403 / 404 / 429,
:class:`~eifi1_server_kit.uploads.UploadRejectedError` 400 / 413 / 415, the translation
review's 422 / 403, :class:`~eifi1_server_kit.auth.AuthError` 400 / 401 / 403 / 409,
user administration's :class:`~eifi1_server_kit.user_admin.AccountError` 409 and
:class:`~eifi1_server_kit.user_admin.RosterQueryError` 422, the settings rule's
:class:`~eifi1_server_kit.settings.PatchNullError` 422, the demo's
:class:`~eifi1_server_kit.demo.DemoError` 403 / 404 / 429 / 503, the dev switch's
:class:`~eifi1_server_kit.dev_switch.DevSwitchError` 404 / 409 / 422, and billing's
:class:`~eifi1_server_kit.billing.BillingError` 400 / 402 / 404 / 409 / 422 / 502 / 503 and
:class:`~eifi1_server_kit.billing.PlanLimitError` 402, a token route's
:class:`~eifi1_server_kit.jobs.JobsTokenError` 401, and the notifications'
:class:`~eifi1_server_kit.notifications.NotificationError` 400 / 409 / 422, and tour
progress's :class:`~eifi1_server_kit.tours.TourProgressError` 422, a legal change's
:class:`~eifi1_server_kit.legal.LegalNoticeError` 409, and a full window's
:class:`~eifi1_server_kit.limiter.ThrottledError` 429, uncoded, with its ``Retry-After``, and
a team's :class:`~eifi1_server_kit.teams.TeamError` 404 / 409).
Most of them are :class:`ValueError` subclasses — on purpose, so one
raised inside a Pydantic validator is still a 422 there — and that is the trap this module
closes: keksdose (``main.py:166``) and Kurvenschmiede (``main.py:193``) each answer every
uncaught ``ValueError`` with a 400, so a kit refusal that slipped past an endpoint's own
``except`` came out as 400 instead of 403, 415 or 422, silently.

:func:`install_contract_error_handlers` registers one handler for each kit base class.
Starlette picks the handler by walking the exception's MRO
(``starlette/_exception_handler.py`` ``_lookup_exception_handler``) and takes the first
class it has one for, so ``FeedbackForbiddenError`` reaches the ``FeedbackError`` handler
before ``ValueError``'s — whichever was registered first. An endpoint's own ``except``
still wins over both; this answers only what nobody caught. The body is FastAPI's own
``HTTPException`` shape, ``{"detail": str(exc)}``, so no client can tell the difference —
plus ``"code"`` for a refusal that carries one (:class:`~eifi1_server_kit.auth.AuthError`:
``{"detail": "Invalid credentials", "code": "invalid_credentials"}``), which the kit's
pages switch on instead of the English detail — and the refusal's ``extra`` fields, for
one that names something (:class:`~eifi1_server_kit.user_admin.AccountError`: kastlan's
``{"detail": …, "code": "last_admin", "companies": [...]}``; a plan limit's ``dimension``,
``plan``, ``limit`` and ``used``) — and the refusal's
``headers``, for one that carries a ``Retry-After``
(:class:`~eifi1_server_kit.demo.DemoError`'s ``demo_rate_limited``).

kastlan routes its refusals through ``DomainError`` and may keep mapping kit errors
there; the installer is the same answer without the mapping.

**A 422 never echoes the request** (0.17.0). FastAPI's own ``RequestValidationError``
answer puts each error's ``input`` (and ``ctx``, and pydantic's ``url``) in the body — so
a too-long password in ``LoginRequest``, ``EmailChangeRequest`` or ``DeletionRequest``, a
malformed ``EmailChangeConfirm`` token, any body's values came back in the 422 and landed
in request and response logs. On a FastAPI app the installer also registers
:func:`validation_error_response`: FastAPI's same shape, ``{"detail": [{"type", "loc",
"msg"}, ...]}``, without ``input``, ``ctx`` or ``url``, for every route — no app has to
take bodies untyped and parse them by hand. An app's own ``RequestValidationError``
handler is kept: registered before the call, the kit leaves it alone; registered after,
it replaces the kit's as any later registration does. ``redact_validation_errors=False``
keeps FastAPI's echoing answer.

**The app's own errors, by option** (0.33, round A of the kit inventory A4). Every app
registered the same three handlers beside the kit's (Kurvenschmiede ``main.py``
``_unhandled_to_500``, ``_invalid_server_data_to_500``, ``_value_error_to_400``; Staunlabor
``main._unhandled``, ``_value_error_to_400``; keksdose ``main._value_error_to_400``,
``_schema_failure_is_a_crash``):

* ``unhandled_errors=True`` — a crash answers ``500 {"detail": SERVER_ERROR_DETAIL,
  "error_id": "<8 hex>"}`` instead of Starlette's bare text, which no client can read a
  ``detail`` from; the traceback is logged at ERROR under that id, the method and the route's
  TEMPLATE (never the path as sent, which may carry a token), so a bug report quoting the id
  finds its line. ``expose_error_detail=True`` adds the exception's type and message to the
  sentence: a laptop's choice, never a deployment's.
* ``value_errors=True`` — an uncaught ``ValueError`` answers ``400 {"detail": str(exc)}``:
  the domain's "this combination cannot be", said once instead of a ``try`` per endpoint.
  The kit's refusals are ``ValueError`` s too and keep their own status (their handlers come
  first by MRO).
* Either way, **a server-side validation error is a 500, never a 400**: pydantic's
  ``ValidationError`` raised in a route's BODY is the server's own model refusing the server's
  own data (a response built by hand, a stored row read back) — the caller's input never gets
  there, FastAPI refuses it as a 422 first — and ``PydanticSerializationError`` is the same
  one step later. Both are ``ValueError`` s, so without this the 400 above would blame the
  caller and log nothing (Kurvenschmiede's third plan F15, keksdose's 5xx alert).

An app's own handler for any of these classes, registered before the call, is kept.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import Scope

from eifi1_server_kit.auth.errors import AuthError
from eifi1_server_kit.billing.errors import BillingError, PlanLimitError
from eifi1_server_kit.demo import DemoError
from eifi1_server_kit.dev_switch import DevSwitchError
from eifi1_server_kit.feedback.errors import FeedbackError
from eifi1_server_kit.jobs import JobsTokenError
from eifi1_server_kit.legal import LegalNoticeError
from eifi1_server_kit.limiter import ThrottledError
from eifi1_server_kit.notifications.errors import NotificationError
from eifi1_server_kit.settings import PatchNullError
from eifi1_server_kit.teams.errors import TeamError
from eifi1_server_kit.tours.errors import TourProgressError
from eifi1_server_kit.translation_review.scope import (
    TranslationAccessError,
    TranslationAreaError,
    TranslationLocaleError,
)
from eifi1_server_kit.uploads import UploadRejectedError
from eifi1_server_kit.user_admin.errors import AccountError
from eifi1_server_kit.user_admin.roster import RosterQueryError

if TYPE_CHECKING:
    from fastapi.exceptions import RequestValidationError

__all__ = [
    "CONTRACT_ERRORS",
    "SERVER_DATA_ERRORS",
    "SERVER_ERROR_DETAIL",
    "contract_error_response",
    "install_contract_error_handlers",
    "server_error_handler",
    "validation_error_response",
    "value_error_response",
]

logger = logging.getLogger("eifi1_server_kit.errors")

#: The sentence of a crash's 500 (Kurvenschmiede's): the ``error_id`` beside it is what a bug
#: report quotes.
SERVER_ERROR_DETAIL = "The server hit an unexpected error."

#: The server's own data refused by its own models: a ``ValidationError`` raised in a route's
#: body, a value JSON has no form for. ``ValueError`` s both, answered as crashes, never 400s.
SERVER_DATA_ERRORS: tuple[type[Exception], ...] = (ValidationError, PydanticSerializationError)

#: A Starlette exception handler.
type _Handler = Callable[[Request, Exception], Awaitable[Response]]

#: Every kit exception base that carries a ``status_code``; subclasses are covered by MRO.
CONTRACT_ERRORS: tuple[type[Exception], ...] = (
    FeedbackError,
    UploadRejectedError,
    TranslationLocaleError,
    TranslationAreaError,
    TranslationAccessError,
    AuthError,
    AccountError,
    RosterQueryError,
    PatchNullError,
    DemoError,
    DevSwitchError,
    BillingError,
    PlanLimitError,
    JobsTokenError,
    NotificationError,
    TourProgressError,
    LegalNoticeError,
    ThrottledError,
    TeamError,
)


async def contract_error_response(_request: Request, exc: Exception) -> Response:
    """``{"detail": str(exc)}`` at the refusal's own ``status_code`` — the handler
    :func:`install_contract_error_handlers` registers, for an app that registers it itself.

    A refusal with a ``code`` (:class:`~eifi1_server_kit.auth.AuthError`,
    :class:`~eifi1_server_kit.user_admin.AccountError`,
    :class:`~eifi1_server_kit.settings.PatchNullError`) adds it: ``{"detail": …, "code":
    …}``, and then its ``extra`` fields beside them — never in place of them. Those without
    a code answer exactly as before. A refusal's ``headers`` mapping goes on the answer
    (:class:`~eifi1_server_kit.demo.DemoError`'s and
    :class:`~eifi1_server_kit.limiter.ThrottledError`'s ``Retry-After``), as an
    ``HTTPException``'s would.
    """
    body: dict[str, object] = {"detail": str(exc)}
    code = getattr(exc, "code", None)
    if code is not None:
        body["code"] = str(code)
        extra = getattr(exc, "extra", None)
        if isinstance(extra, Mapping):
            body.update({key: value for key, value in extra.items() if key not in body})
    headers = getattr(exc, "headers", None)
    return JSONResponse(
        body,
        status_code=getattr(exc, "status_code", 500),
        headers=dict(headers) if isinstance(headers, Mapping) and headers else None,
    )


async def validation_error_response(_request: Request, exc: Exception) -> Response:
    """FastAPI's 422, ``{"detail": [{"type", "loc", "msg"}, ...]}``, with no error's
    ``input``, ``ctx`` or ``url`` — the ``RequestValidationError`` handler
    :func:`install_contract_error_handlers` registers on a FastAPI app (0.17.0), for an app
    that registers it itself.

    ``loc`` names the field (``["body", "password"]``) and ``msg`` is pydantic's or the
    validator's own words — so a validator of the app's that writes the value into its
    message still echoes it there; the kit's never do.
    """
    errors = cast("RequestValidationError", exc).errors()
    detail = [{"type": error["type"], "loc": list(error["loc"]), "msg": error["msg"]} for error in errors]
    return JSONResponse({"detail": detail}, status_code=422)


def _route_template(scope: Scope) -> str:
    """The matched route's path template, as the app serves it; ``"(no route)"`` before routing.

    FastAPI 0.15x serves an included router's route as the router's own (``scope["route"]`` is
    ``/items/{item_id}`` without the ``/api/v1`` it was included at) and keeps the inclusion's
    effective route beside it, whose template has the prefix; a route on the app (``mount``'s,
    or any FastAPI that copies included routes) has it already.
    """
    fastapi_scope = scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        effective = fastapi_scope.get("effective_route_context")
        template = getattr(getattr(effective, "starlette_route", None), "path_format", None) or getattr(
            effective, "path_format", None
        )
        if isinstance(template, str):
            return template
    template = getattr(scope.get("route"), "path_format", None)
    return template if isinstance(template, str) else "(no route)"


def server_error_handler(*, expose_detail: bool = False, error_logger: logging.Logger | None = None) -> _Handler:
    """The handler :func:`install_contract_error_handlers` registers for a crash with
    ``unhandled_errors=True`` (0.33), for an app that registers it itself::

        app.add_exception_handler(Exception, server_error_handler(expose_detail=settings.show_error_detail))

    It answers ``500 {"detail": SERVER_ERROR_DETAIL, "error_id": "<8 hex>"}`` and logs the
    traceback at ERROR as ``[<error_id>] unhandled error on <METHOD> <route template>`` on
    ``error_logger`` (the kit's ``eifi1_server_kit.errors`` unless given), the exception handed over
    rather than read off the thread. The route's template, never the path as sent: a path may
    carry what a person typed or a token. ``expose_detail`` adds ``<Type>: <message>`` to the
    sentence — the fastest way to the cause on a laptop, an internals leak anywhere else.
    """
    log = error_logger or logger

    async def server_error_response(request: Request, exc: Exception) -> Response:
        error_id = uuid4().hex[:8]
        log.error(
            "[%s] unhandled error on %s %s", error_id, request.method, _route_template(request.scope), exc_info=exc
        )
        detail = f"{SERVER_ERROR_DETAIL} {type(exc).__name__}: {exc}" if expose_detail else SERVER_ERROR_DETAIL
        return JSONResponse({"detail": detail, "error_id": error_id}, status_code=500)

    return server_error_response


async def value_error_response(_request: Request, exc: Exception) -> Response:
    """``400 {"detail": str(exc)}`` — the handler :func:`install_contract_error_handlers`
    registers for an uncaught ``ValueError`` with ``value_errors=True`` (0.33), for an app that
    registers it itself."""
    return JSONResponse({"detail": str(exc)}, status_code=400)


def _is_fastapi(app: Starlette) -> bool:
    return any(cls.__module__.split(".")[0] == "fastapi" for cls in type(app).__mro__)


def _add_unless_handled(app: Starlette, key: Any, handler: _Handler) -> None:
    """Register ``handler`` unless the app already handles ``key`` itself (registered before)."""
    if key not in app.exception_handlers and not (key is Exception and 500 in app.exception_handlers):
        app.add_exception_handler(key, handler)


def install_contract_error_handlers(
    app: Starlette,
    *,
    redact_validation_errors: bool = True,
    unhandled_errors: bool = False,
    value_errors: bool = False,
    expose_error_detail: bool = False,
    error_logger: logging.Logger | None = None,
) -> None:
    """Answer every uncaught kit refusal at its contract status, beside any ``ValueError`` handler.

    Call it while building the app, before the first request (Starlette builds its
    middleware stack, handlers included, once). Works on a FastAPI app — it is a
    Starlette one.

    On a FastAPI app it also answers every request validation error with
    :func:`validation_error_response` — FastAPI's 422 without the request's values
    (0.17.0) — unless the app registered its own ``RequestValidationError`` handler
    before the call (kept) or after it (replaces the kit's), or passes
    ``redact_validation_errors=False``.

    The app's own errors, by option (0.33; all off, so an app calling it as before answers as
    before)::

        install_contract_error_handlers(app, unhandled_errors=True, value_errors=True,
                                        expose_error_detail=settings.show_error_detail)

    * ``unhandled_errors`` — every crash a ``500`` with an ``error_id``, logged under it
      (:func:`server_error_handler`; ``expose_error_detail`` adds the exception's type and
      message, ``error_logger`` is the app's logger for the line);
    * ``value_errors`` — every other uncaught ``ValueError`` a ``400`` with its message
      (:func:`value_error_response`);
    * with either, :data:`SERVER_DATA_ERRORS` — the server's own data refused by its models —
      answer as a crash, never as the caller's 400.

    An app's own handler for ``Exception`` (or ``500``), ``ValueError`` or one of
    :data:`SERVER_DATA_ERRORS`, registered before the call, is kept.
    """
    for error in CONTRACT_ERRORS:
        app.add_exception_handler(error, contract_error_response)
    if redact_validation_errors and _is_fastapi(app):
        from fastapi.exception_handlers import request_validation_exception_handler
        from fastapi.exceptions import RequestValidationError

        if app.exception_handlers.get(RequestValidationError) in (None, request_validation_exception_handler):
            app.add_exception_handler(RequestValidationError, validation_error_response)
    if not (unhandled_errors or value_errors):
        return
    crash = server_error_handler(expose_detail=expose_error_detail, error_logger=error_logger)
    for error in SERVER_DATA_ERRORS:
        _add_unless_handled(app, error, crash)
    if value_errors:
        _add_unless_handled(app, ValueError, value_error_response)
    if unhandled_errors:
        _add_unless_handled(app, Exception, crash)
