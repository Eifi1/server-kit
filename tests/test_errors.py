"""The kit's refusals answered at their contract status — even beside a ``ValueError`` → 400
handler, which is what keksdose (``main.py:166``) and Kurvenschmiede (``main.py:193``) have."""

from __future__ import annotations

import logging
import re
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import PydanticSerializationError
from starlette.applications import Starlette
from starlette.routing import Route

from eifi1_server_kit.assistant import AssistantError
from eifi1_server_kit.auth import AuthError, AuthErrorCode, LoginRequest
from eifi1_server_kit.billing import BillingError, BillingErrorCode, PaddleError, PlanLimitError
from eifi1_server_kit.demo import DemoError
from eifi1_server_kit.dev_switch import DevSwitchError
from eifi1_server_kit.errors import (
    CONTRACT_ERRORS,
    SERVER_DATA_ERRORS,
    SERVER_ERROR_DETAIL,
    contract_error_response,
    install_contract_error_handlers,
    server_error_handler,
    validation_error_response,
    value_error_response,
)
from eifi1_server_kit.feedback import (
    CrashCategoryNotAssignableError,
    FeedbackError,
    FeedbackForbiddenError,
    UnknownAttachmentUrlError,
)
from eifi1_server_kit.jobs import JobError, JobsTokenError
from eifi1_server_kit.legal import LegalNoticeError
from eifi1_server_kit.legal.service import LegalChangeError
from eifi1_server_kit.limiter import ThrottledError
from eifi1_server_kit.notifications import NotificationError
from eifi1_server_kit.settings import PatchNullError
from eifi1_server_kit.teams import TeamError
from eifi1_server_kit.tours import TourProgressError
from eifi1_server_kit.translation_review import TranslationAccessError, TranslationAreaError, TranslationLocaleError
from eifi1_server_kit.uploads import (
    EmptyUploadError,
    NotAnImageError,
    UnsupportedUploadTypeError,
    UploadRejectedError,
    UploadTooLargeError,
)
from eifi1_server_kit.user_admin import (
    AccountError,
    AccountErrorCode,
    DeletionRequest,
    EmailChangeConfirm,
    EmailChangeRequest,
    RosterQueryError,
)

RAISED: dict[str, tuple[Exception, int]] = {
    "forbidden": (FeedbackForbiddenError("Not your report"), 403),
    "crash": (CrashCategoryNotAssignableError("CRASH is filed by the error boundary"), 422),
    "url": (UnknownAttachmentUrlError("not an attachment of this app"), 422),
    "empty": (EmptyUploadError("The file is empty."), 400),
    "huge": (UploadTooLargeError("The file is larger than 10 MB."), 413),
    "lying": (NotAnImageError("can't be read as one"), 400),
    "type": (UnsupportedUploadTypeError("Only images, PDF or text files are allowed."), 415),
    "locale": (TranslationLocaleError("Unknown locale 'de'"), 422),
    "area": (TranslationAreaError("Unknown area 'x'"), 422),
    "access": (TranslationAccessError("Not granted for locale 'fr'"), 403),
    "roster": (RosterQueryError("Unknown sort key 'plan'"), 422),
    "jobs": (JobsTokenError(), 401),
    "legal_notice": (LegalNoticeError("the change terms:2026-12-15 needed its mail by 2026-11-15"), 409),
    "plain": (ValueError("an app's own invalid input"), 400),
}

#: The coded refusals answer ``{"detail", "code"}`` (§5.2), and the user-admin and billing ones too.
CODED: dict[str, tuple[AuthError | AccountError | BillingError, int]] = {
    "credentials": (AuthError(AuthErrorCode.INVALID_CREDENTIALS), 401),
    "closed": (AuthError(AuthErrorCode.REGISTRATION_CLOSED), 403),
    "taken": (AuthError(AuthErrorCode.EMAIL_TAKEN, "That address has an account"), 409),
    "token": (AuthError(AuthErrorCode.TOKEN_INVALID), 400),
    "expired": (AuthError(AuthErrorCode.TOKEN_EXPIRED), 400),
    "session_ended": (AuthError(AuthErrorCode.SESSION_ENDED), 401),
    "last_admin": (AccountError(AccountErrorCode.LAST_ADMIN), 409),
    "mismatch": (AccountError(AccountErrorCode.CONFIRMATION_MISMATCH), 409),
    "billing_off": (BillingError(BillingErrorCode.BILLING_DISABLED), 404),
    "read_only": (BillingError(BillingErrorCode.BILLING_READ_ONLY), 402),
    "provider_down": (BillingError(BillingErrorCode.BILLING_PROVIDER_UNAVAILABLE), 502),
    "not_at_provider": (BillingError(BillingErrorCode.BILLING_NOT_AT_PROVIDER), 409),
    "subscribed": (BillingError(BillingErrorCode.BILLING_ALREADY_SUBSCRIBED), 409),
    "not_sold": (BillingError(BillingErrorCode.BILLING_PLAN_NOT_SOLD), 422),
    # Paddle's own words stay on the exception; the body says the kit's (§14.2).
    "paddle": (PaddleError(404, paddle_code="not_found", paddle_detail="Entity ctm_x not found"), 502),
    "paddle_key": (PaddleError(403, paddle_code="forbidden"), 503),
}


def _app(*, value_error_first: bool) -> FastAPI:
    app = FastAPI()

    async def value_error_to_400(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    if value_error_first:
        app.add_exception_handler(ValueError, value_error_to_400)
    install_contract_error_handlers(app)
    if not value_error_first:
        app.add_exception_handler(ValueError, value_error_to_400)

    @app.get("/raise/{name}")
    async def raising(name: str) -> None:
        raise RAISED[name][0]

    @app.get("/coded/{name}")
    async def coded(name: str) -> None:
        raise CODED[name][0]

    @app.get("/companies")
    async def companies() -> None:
        raise AccountError(AccountErrorCode.LAST_ADMIN, extra={"companies": ["Example AG", "Muster GmbH"]})

    @app.get("/plan-limit")
    async def plan_limit() -> None:
        raise PlanLimitError(dimension="budgets", plan="free", limit=1, used=1)

    @app.get("/caught")
    async def caught() -> None:
        try:
            raise FeedbackForbiddenError("Not your report")
        except FeedbackError as exc:
            raise HTTPException(404, "Feedback not found") from exc

    return app


@pytest.mark.parametrize("value_error_first", [True, False])
async def test_every_kit_refusal_keeps_its_status_beside_a_value_error_handler(value_error_first: bool) -> None:
    """Starlette resolves a handler along the exception's MRO, so the kit's classes win over
    ``ValueError`` whichever was registered first."""
    transport = ASGITransport(app=_app(value_error_first=value_error_first))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for name, (exc, status_code) in RAISED.items():
            response = await client.get(f"/raise/{name}")
            assert (response.status_code, response.json()) == (status_code, {"detail": str(exc)}), name
        for name, (auth_exc, status_code) in CODED.items():
            response = await client.get(f"/coded/{name}")
            expected = {"detail": str(auth_exc), "code": auth_exc.code.value}
            assert (response.status_code, response.json()) == (status_code, expected), name
        # A refusal that names something carries it beside the code (kastlan's companies, §6.4).
        named = await client.get("/companies")
        assert (named.status_code, named.json()) == (
            409,
            {
                "detail": "This would leave no active admin",
                "code": "last_admin",
                "companies": ["Example AG", "Muster GmbH"],
            },
        )
        # A plan limit names the dimension, the plan, the limit and the count (billing §3.4).
        limited = await client.get("/plan-limit")
        assert (limited.status_code, limited.json()) == (
            402,
            {
                "detail": "The free plan's limit on budgets is 1",
                "code": "plan_limit",
                "dimension": "budgets",
                "plan": "free",
                "limit": 1,
                "used": 1,
            },
        )
        # An endpoint's own mapping still comes first (Kurvenschmiede's foreign row is a 404).
        caught = await client.get("/caught")
        assert (caught.status_code, caught.json()) == (404, {"detail": "Feedback not found"})


async def test_a_bare_starlette_app_takes_it_too() -> None:
    async def refuse(_request: Request) -> None:
        raise UnsupportedUploadTypeError("Only images, PDF or text files are allowed.")

    app = Starlette(routes=[Route("/upload", refuse, methods=["POST"])])
    install_contract_error_handlers(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/upload")
    assert response.status_code == 415
    assert response.json() == {"detail": "Only images, PDF or text files are allowed."}


def test_the_registered_classes_are_every_kit_refusal_with_a_status() -> None:
    assert set(CONTRACT_ERRORS) == {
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
        JobError,
        NotificationError,
        TourProgressError,
        LegalNoticeError,
        LegalChangeError,
        ThrottledError,
        TeamError,
        AssistantError,
    }
    for error in CONTRACT_ERRORS:
        assert isinstance(getattr(error, "status_code", None), int), error


async def test_extra_fields_never_replace_the_detail_or_the_code() -> None:
    """Set on the instance after construction, past ``AccountError``'s own check."""
    error = AccountError(AccountErrorCode.OTHER_COMPANIES)
    error.extra = {"code": "spoofed", "detail": "spoofed", "companies": ["Example AG"]}
    response = await contract_error_response(None, error)  # type: ignore[arg-type]
    assert response.body == (
        b'{"detail":"This account belongs to other companies too","code":"other_companies","companies":["Example AG"]}'
    )


async def test_the_handler_answers_a_stray_exception_as_a_server_error() -> None:
    """Registered by hand on something that is not a kit refusal, it does not invent a 4xx."""
    response = await contract_error_response(None, RuntimeError("boom"))  # type: ignore[arg-type]
    assert response.status_code == 500 and response.body == b'{"detail":"boom"}'


# --- 0.17.0: a 422 never echoes the body ------------------------------------------------

SECRET = "hunter2-" + "x" * 200  # past bcrypt's 72 bytes: a too-long password, still a secret


def _validating_app(*, own_handler: str | None = None, **install: Any) -> FastAPI:
    """The four bodies that carry a password or a token, behind ``install_contract_error_handlers``.

    ``own_handler`` is ``"before"`` / ``"after"`` for an app that registers its own
    ``RequestValidationError`` handler before or after the kit's call."""
    app = FastAPI()

    async def own(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": "the app's own"})

    if own_handler == "before":
        app.add_exception_handler(RequestValidationError, own)
    install_contract_error_handlers(app, **install)
    if own_handler == "after":
        app.add_exception_handler(RequestValidationError, own)

    @app.post("/auth/login")
    async def login(body: LoginRequest) -> None: ...

    @app.post("/auth/me/email")
    async def email(body: EmailChangeRequest) -> None: ...

    @app.post("/auth/me/email/confirm")
    async def confirm(body: EmailChangeConfirm) -> None: ...

    @app.post("/auth/me/deletion")
    async def deletion(body: DeletionRequest) -> None: ...

    @app.get("/items/{item_id}")
    async def item(item_id: int) -> None: ...

    return app


async def _post(app: FastAPI, path: str, **kwargs: object) -> tuple[int, str, object]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request("POST" if path.startswith("/auth") else "GET", path, **kwargs)  # type: ignore[arg-type]
    return response.status_code, response.text, response.json()


async def test_a_too_long_password_is_refused_without_echoing_it() -> None:
    status, text, body = await _post(
        _validating_app(), "/auth/login", json={"email": "ada@example.com", "password": SECRET}
    )
    assert status == 422
    assert SECRET not in text and "hunter2" not in text and "ada@example.com" not in text
    [error] = body["detail"]  # type: ignore[index]
    assert set(error) == {"type", "loc", "msg"}
    assert (error["type"], error["loc"]) == ("value_error", ["body", "password"])
    assert error["msg"].startswith("Value error, Password must be at most 72 bytes")


async def test_a_malformed_body_echoes_none_of_its_values() -> None:
    app = _validating_app()
    # A too-long password, an unknown field beside it (extra="forbid"), and a missing one.
    status, text, body = await _post(
        app, "/auth/me/email", json={"password": SECRET, "new_emial": "ada@example.com", "note": "sk-live-123"}
    )
    assert status == 422
    for value in (SECRET, "hunter2", "ada@example.com", "sk-live-123"):
        assert value not in text
    assert sorted((error["type"], tuple(error["loc"])) for error in body["detail"]) == [  # type: ignore[index]
        ("extra_forbidden", ("body", "new_emial")),
        ("extra_forbidden", ("body", "note")),
        ("missing", ("body", "new_email")),
        ("value_error", ("body", "password")),
    ]
    for error in body["detail"]:  # type: ignore[index]
        assert set(error) == {"type", "loc", "msg"} and error["msg"]
    # A token past its 256 characters, a wrong-typed password, a body that is no object.
    token = "tok_" + "y" * 300
    status, text, _ = await _post(app, "/auth/me/email/confirm", json={"token": token})
    assert status == 422 and token not in text and "url" not in text and "ctx" not in text
    status, text, _ = await _post(app, "/auth/me/deletion", json={"password": ["hunter2"], "confirm_email": SECRET})
    assert status == 422 and "hunter2" not in text
    status, text, _ = await _post(app, "/auth/login", json=["hunter2", SECRET])
    assert status == 422 and "hunter2" not in text
    # JSON that does not parse: FastAPI's json_invalid, its position kept.
    status, text, body = await _post(
        app, "/auth/login", content=b'{"password": "hunter2"', headers={"content-type": "application/json"}
    )
    assert status == 422 and "hunter2" not in text
    assert body["detail"][0]["type"] == "json_invalid"  # type: ignore[index]
    # Every route, not only bodies: a path parameter is answered the same way.
    status, text, body = await _post(app, "/items/secret-path-value")
    assert status == 422 and "secret-path-value" not in text
    assert body["detail"][0]["loc"] == ["path", "item_id"]  # type: ignore[index]


async def test_an_apps_own_validation_handler_is_kept_whichever_comes_first() -> None:
    for order in ("before", "after"):
        status, _, body = await _post(_validating_app(own_handler=order), "/auth/login", json={})
        assert (status, body) == (400, {"detail": "the app's own"}), order


async def test_redaction_can_be_switched_off() -> None:
    status, text, _ = await _post(
        _validating_app(redact_validation_errors=False),
        "/auth/login",
        json={"email": "ada@example.com", "password": SECRET},
    )
    assert status == 422 and SECRET in text  # FastAPI's own answer, input and all


async def test_a_bare_starlette_app_gets_no_validation_handler() -> None:
    app = Starlette()
    install_contract_error_handlers(app)
    assert RequestValidationError not in app.exception_handlers


async def test_the_redacting_handler_drops_input_ctx_and_url() -> None:
    exc = RequestValidationError(
        [
            {
                "type": "string_too_long",
                "loc": ("body", "token"),
                "msg": "String should have at most 256 characters",
                "input": "tok_secret",
                "ctx": {"max_length": 256},
                "url": "https://errors.pydantic.dev/2/v/string_too_long",
            }
        ]
    )
    response = await validation_error_response(None, exc)  # type: ignore[arg-type]
    assert response.status_code == 422
    assert response.body == (
        b'{"detail":[{"type":"string_too_long","loc":["body","token"],'
        b'"msg":"String should have at most 256 characters"}]}'
    )


# ── the app's own errors, by option (0.33, round A of the kit inventory A4) ──────────────

TOKEN_IN_PATH = "tok_9f8e7d6c5b4a"


class _Row(BaseModel):
    amount: int


def _crashing_app(**install: Any) -> FastAPI:
    """Kurvenschmiede's three handlers' cases: a crash, a server-side validation error, a value
    error, a value that does not serialise — and a kit refusal, which keeps its own status."""
    app = FastAPI()
    router = APIRouter(prefix="/things")

    @router.get("/{token}/crash")
    async def crash(token: str) -> None:
        raise RuntimeError("the engine fell over")

    @router.get("/{token}/stored-row")
    async def stored_row(token: str) -> _Row:
        return _Row.model_validate({"amount": "not a number"})  # the server's own data, refused

    @router.get("/{token}/unserialisable")
    async def unserialisable(token: str) -> None:
        TypeAdapter(object).dump_json(object())

    @router.get("/{token}/combination")
    async def combination(token: str) -> None:
        raise ValueError("a trapezoid that cannot reach its own design lock")

    @router.get("/{token}/forbidden")
    async def forbidden(token: str) -> None:
        raise FeedbackForbiddenError("Not your report")

    app.include_router(router, prefix="/api/v1")
    install_contract_error_handlers(app, **install)
    return app


async def _get(app: FastAPI, what: str) -> tuple[int, Any]:
    # As a server answers: the 500 is sent, and the exception goes on to the server's log.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/api/v1/things/{TOKEN_IN_PATH}/{what}")
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, response.text


async def test_without_the_options_an_app_answers_as_before() -> None:
    app = _crashing_app()
    assert await _get(app, "crash") == (500, "Internal Server Error")
    assert await _get(app, "forbidden") == (403, {"detail": "Not your report"})
    assert ValueError not in app.exception_handlers and Exception not in app.exception_handlers


async def test_a_crash_is_a_500_with_an_error_id_its_log_line_quotes(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.errors"):
        status, body = await _get(_crashing_app(unhandled_errors=True), "crash")
    assert status == 500
    assert body["detail"] == SERVER_ERROR_DETAIL
    assert re.fullmatch(r"[0-9a-f]{8}", body["error_id"])
    (record,) = [r for r in caplog.records if r.name == "eifi1_server_kit.errors"]
    assert record.getMessage() == f"[{body['error_id']}] unhandled error on GET /api/v1/things/{{token}}/crash"
    assert record.exc_info is not None and isinstance(record.exc_info[1], RuntimeError)
    assert TOKEN_IN_PATH not in record.getMessage()  # the template, never the path as sent


async def test_the_detail_names_the_exception_only_where_the_app_allows_it(caplog: pytest.LogCaptureFixture) -> None:
    own = logging.getLogger("demoapp.errors")
    with caplog.at_level(logging.ERROR, logger="demoapp.errors"):
        _, body = await _get(_crashing_app(unhandled_errors=True, expose_error_detail=True, error_logger=own), "crash")
    assert body["detail"] == f"{SERVER_ERROR_DETAIL} RuntimeError: the engine fell over"
    assert [r.name for r in caplog.records if body["error_id"] in r.getMessage()] == ["demoapp.errors"]


@pytest.mark.parametrize("options", [{"value_errors": True}, {"value_errors": True, "unhandled_errors": True}])
async def test_a_value_error_is_the_caller_s_400_and_the_server_s_own_data_a_500(options: dict[str, bool]) -> None:
    app = _crashing_app(**options)
    assert await _get(app, "combination") == (400, {"detail": "a trapezoid that cannot reach its own design lock"})
    for server_side in ("stored-row", "unserialisable"):
        status, body = await _get(app, server_side)
        assert status == 500 and body["detail"] == SERVER_ERROR_DETAIL and "error_id" in body, server_side
    assert await _get(app, "forbidden") == (403, {"detail": "Not your report"})


async def test_value_errors_alone_leave_a_crash_to_the_server() -> None:
    app = _crashing_app(value_errors=True)
    assert await _get(app, "crash") == (500, "Internal Server Error")


async def test_unhandled_errors_alone_answer_a_value_error_as_a_crash() -> None:
    status, body = await _get(_crashing_app(unhandled_errors=True), "combination")
    assert status == 500 and body["detail"] == SERVER_ERROR_DETAIL


async def test_an_app_s_own_handlers_registered_first_are_kept() -> None:
    app = FastAPI()

    async def teapot(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"mine": type(exc).__name__}, status_code=418)

    app.add_exception_handler(ValueError, teapot)
    app.add_exception_handler(ValidationError, teapot)
    app.add_exception_handler(500, teapot)

    @app.get("/combination")
    async def combination() -> None:
        raise ValueError("mine")

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("mine")

    install_contract_error_handlers(app, unhandled_errors=True, value_errors=True)
    assert app.exception_handlers[ValueError] is teapot
    assert app.exception_handlers[ValidationError] is teapot
    assert Exception not in app.exception_handlers
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/combination")).json() == {"mine": "ValueError"}
        assert (await client.get("/crash")).json() == {"mine": "RuntimeError"}


async def test_a_crash_before_any_route_is_logged_without_one(caplog: pytest.LogCaptureFixture) -> None:
    app = Starlette()
    install_contract_error_handlers(app, unhandled_errors=True)

    class Broken:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            raise RuntimeError("a middleware fell over")

    app.add_middleware(Broken)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.errors"):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(f"/anything/{TOKEN_IN_PATH}")
    assert response.status_code == 500 and response.json()["detail"] == SERVER_ERROR_DETAIL
    assert caplog.records[-1].getMessage().endswith("unhandled error on GET (no route)")


async def test_a_route_built_on_the_app_names_its_own_template(caplog: pytest.LogCaptureFixture) -> None:
    """``mount``'s routes, and a FastAPI that copies included routes: the route has the prefix."""
    app = FastAPI()

    @app.get("/api/v1/direct/{token}")
    async def direct(token: str) -> None:
        raise RuntimeError("down")

    install_contract_error_handlers(app, unhandled_errors=True)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.errors"):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get(f"/api/v1/direct/{TOKEN_IN_PATH}")
    assert caplog.records[-1].getMessage().endswith("unhandled error on GET /api/v1/direct/{token}")


async def test_the_handlers_answer_when_registered_by_hand() -> None:
    response = await value_error_response(None, ValueError("no"))  # type: ignore[arg-type]
    assert (response.status_code, response.body) == (400, b'{"detail":"no"}')
    handler = server_error_handler()
    request = Request({"type": "http", "method": "POST", "headers": [], "path": "/x"})
    crashed = await handler(request, RuntimeError("down"))
    assert crashed.status_code == 500


async def test_a_fastapi_without_an_effective_route_names_the_matched_one(caplog: pytest.LogCaptureFixture) -> None:
    """A FastAPI that keeps no inclusion context in its scope: the matched route's template."""

    class Matched:
        path_format = "/api/v1/things/{token}"

    scope = {"type": "http", "method": "GET", "headers": [], "fastapi": {}, "route": Matched()}
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.errors"):
        await server_error_handler()(Request(scope), RuntimeError("down"))
    assert caplog.records[-1].getMessage().endswith("unhandled error on GET /api/v1/things/{token}")
    assert (ValidationError, PydanticSerializationError) == SERVER_DATA_ERRORS
