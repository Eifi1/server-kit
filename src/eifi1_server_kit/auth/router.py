"""The account routes as router factories: ``auth_router(AuthDeps(...))`` and
``invitations_admin_router(...)``.

Layer 2 (``docs/auth-harmonization.md`` §12.3 in ``Eifi1/ui-kit``; the pattern of
:func:`eifi1_server_kit.feedback.router.feedback_router`), behind the ``fastapi`` extra, and
the passkey routes behind the ``passkeys`` extra too; with a ``two_factor`` store and a
``secret_seal`` (0.32, keksdose's KG-1), the two-factor routes. The app passes its stores as
dependencies on the request's session, its signer, hasher and mailer, its policy, its hooks
dependency, and the schema subclasses it extends; and includes the routers as its own::

    deps = AuthDeps(
        users=user_store, sessions=session_store, tokens=token_store, invitations=invitation_store,
        log=admin_log, after_commit=after_commit, hooks=account_hooks,
        signer=jwt_signer, hasher=bcrypt_hasher, mailer=mailer, mail_backend=settings.mail_backend,
        policy=AccountPolicy(app="staunlabor", app_name="Staunlabor", contact="support@staunlabor.app",
                             links=AccountLinks(base_url=settings.app_base_url)),
        passkeys=passkey_store, relying_party=RelyingParty(rp_id=..., rp_name="Staunlabor", origins=(...,)),
        client_address=caller_address,
    )
    app.include_router(auth_router(deps), prefix="/api/v1")
    app.include_router(invitations_admin_router(deps), prefix="/api/v1")
    app.state.auth_limiters = AuthLimiters()
    install_contract_error_handlers(app)

**One** :func:`current_user` **for every router** (§12.3): the dependency the account routes
check the bearer with — the token, its session row, the cut-off, the account active, the
app's ``bind`` — so ``FeedbackDeps.actor`` and ``TranslationReviewDeps.reviewer`` map that
user instead of checking a bearer a second time. :func:`admin_guard` is built on it. Both are
the same callables for the same ``deps`` however often they are asked for, so FastAPI runs
each once per request.

**The router raises no** ``HTTPException``: every refusal is a coded kit refusal (§12.5 item
3), answered by :func:`~eifi1_server_kit.errors.install_contract_error_handlers`; a signed-in
route answers ``401`` only about the session, never for a wrong input. The limits are the
app's :class:`~eifi1_server_kit.auth.AuthLimiters` on ``app.state.auth_limiters``, each window
keyed by the app's ``client_address`` (the kit's ``limiter.caller_address`` since 0.33).

No ``from __future__ import annotations`` here, on purpose: the endpoints' parameter types
are the app's models, closed over in the factory, and FastAPI cannot resolve a string
annotation that names a local.
"""

import asyncio
import json
import time
import types
import weakref
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, cast

from pydantic import BaseModel

from eifi1_server_kit.auth.accounts import full_name
from eifi1_server_kit.auth.errors import AuthError, AuthErrorCode
from eifi1_server_kit.auth.limits import AuthLimiters
from eifi1_server_kit.auth.mails import AccountMailText, account_mail_texts
from eifi1_server_kit.auth.passkeys import RelyingParty
from eifi1_server_kit.auth.passwords import absent_account_check
from eifi1_server_kit.auth.ports import PasswordHasher, SecretSeal, TokenSigner
from eifi1_server_kit.auth.schemas import (
    DeletionResult,
    DeletionTerms,
    EmailChangeConfirmed,
    EmailChangeState,
    EmailVerificationStatus,
    InvitationAccepted,
    InvitationCheck,
    LoginRequest,
    PasskeyLoginFinish,
    PasskeyOptions,
    PasskeyRegistrationBegin,
    PasskeyRegistrationFinish,
    PasskeyRename,
    PasskeyResponse,
    PasswordChangeChallenge,
    PasswordChangeRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    PasswordResetState,
    ProfileUpdate,
    RefreshRequest,
    RegisterRequest,
    SessionInfo,
    SetPasswordRequest,
    TokenRequest,
    TokenResponse,
    TwoFactorBackupCodesRequest,
    TwoFactorChallenge,
    TwoFactorConfirm,
    TwoFactorDisableRequest,
    TwoFactorEnabled,
    TwoFactorLogin,
    TwoFactorSetup,
    TwoFactorSetupRequest,
    TwoFactorStatus,
    UserResponse,
)
from eifi1_server_kit.auth.service import (
    AUTH_THROTTLED,
    AccountPolicy,
    AccountService,
    AuthHooks,
    ChallengeIssued,
    IssuedSession,
    SignedIn,
    TwoFactorChallengeIssued,
)
from eifi1_server_kit.clock import Clock, utc_now
from eifi1_server_kit.feedback.ports import FeedbackActor
from eifi1_server_kit.limiter import UNKNOWN_CLIENT, charge
from eifi1_server_kit.mail import Mailer, MailText
from eifi1_server_kit.user_admin.export import export_filename
from eifi1_server_kit.user_admin.schemas import (
    MAIL_BACKEND_CONSOLE,
    DeletionRequest,
    EmailChangeConfirm,
    EmailChangeRequest,
    InvitationCreate,
    InvitationIssued,
    InvitationRow,
)

try:
    from fastapi import APIRouter, Depends, Request, Response, status
    from fastapi.encoders import jsonable_encoder
    from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.auth.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit[fastapi]."
    ) from exc

__all__ = [
    "AuthDeps",
    "account_request_window",
    "account_service",
    "admin_guard",
    "app_account_service",
    "app_admin",
    "app_current_user",
    "app_feedback_actor",
    "app_state_limiters",
    "auth_router",
    "current_user",
    "install_account_layer",
    "invitations_admin_router",
    "no_hooks",
    "peer_address",
]

#: The longest ``User-Agent`` a session row keeps as its device.
_DEVICE_LENGTH = 255
_bearer = HTTPBearer(auto_error=False, description="The access token of a session (§6.2).")


def account_request_window(deps: AuthDeps) -> Callable[[Request], None]:
    """The dependency that charges every account and admin route to one window per address
    (``AuthLimiters.requests``, 0.31): ``auth_router``, ``invitations_admin_router`` and
    ``user_admin_router`` put it on their routers. ``requests=None``: nothing charged."""

    def request_window(request: Request) -> None:
        window = deps.limiters(request).requests
        if window is not None:
            charge(window, deps.client_address(request), AUTH_THROTTLED["requests"])

    return request_window


def app_state_limiters(request: Request) -> AuthLimiters:
    """The app's :class:`~eifi1_server_kit.auth.AuthLimiters`, read per request from
    ``app.state.auth_limiters`` — built once in ``create_app``, so a test that builds an app
    per test starts with empty windows."""
    limiters: AuthLimiters = request.app.state.auth_limiters
    return limiters


def peer_address(request: Request) -> str:
    """The TCP peer: ``AuthDeps.client_address``'s default, right only for a process no proxy
    fronts. Behind one, pass the kit's
    :func:`~eifi1_server_kit.limiter.caller_address` (0.33): ``caller_address(get_settings,
    edge_header="x-<app>-edge")``, the app's :class:`~eifi1_server_kit.limiter.EdgeSettings`
    read at every request."""
    return request.client.host if request.client else UNKNOWN_CLIENT


async def no_hooks() -> AuthHooks[Any, Any]:
    """``AuthDeps.hooks``' default: no hook at all."""
    return AuthHooks()


async def _absent() -> None:
    """A store the app did not give."""
    return None


@dataclass(frozen=True, slots=True, kw_only=True, eq=False, weakref_slot=True)
class AuthDeps:
    """What an app hands :func:`auth_router` (§12.3): its stores as dependencies on the
    request's session, its objects, its policy, the schema subclasses it extends, and its
    choices. Compared by identity: :func:`current_user` is one callable per ``AuthDeps``."""

    # The app's dependencies, each answering its store on the request's session (ports).
    #: ``UserStore``.
    users: Callable[..., Any]
    #: ``SessionStore``.
    sessions: Callable[..., Any]
    #: ``OneTimeTokenStore``.
    tokens: Callable[..., Any]
    #: ``InvitationStore``.
    invitations: Callable[..., Any]
    #: ``AdminActionLog``.
    log: Callable[..., Any]
    #: ``AfterCommit``: the request's queue for the work after its commit.
    after_commit: Callable[..., Any]
    #: The app's :class:`~eifi1_server_kit.auth.service.AuthHooks` for this request (§12.3:
    #: a dependency, so a hook works in the request's transaction).
    hooks: Callable[..., Any] = no_hooks
    #: ``PasskeyStore``: mounts the passkey routes, with ``relying_party``.
    passkeys: Callable[..., Any] | None = None
    #: ``TwoFactorStore`` (0.32): mounts the two-factor routes, with ``secret_seal``.
    two_factor: Callable[..., Any] | None = None
    # The app's objects.
    signer: TokenSigner
    hasher: PasswordHasher
    mailer: Mailer
    #: The transport's name (``console``, ``resend``, ``smtp``): an admin's answer carries a
    #: link only while it is ``console`` (§12.5 item 11).
    mail_backend: str
    policy: AccountPolicy
    relying_party: RelyingParty | None = None
    #: The TOTP secret's seal (0.32): :class:`~eifi1_server_kit.auth.seal.SecretBox`, or the
    #: app's own :class:`~eifi1_server_kit.auth.ports.SecretSeal`.
    secret_seal: SecretSeal | None = None
    #: The app's factory for the never-list routes: ``demo_guard("passkeys")``. ``None``: the
    #: service's own ``refuse_demo`` is the only check.
    demo_guard: Callable[[str], Callable[..., Any]] | None = None
    # The app's request bodies (subclasses of the kit's).
    register_model: type[RegisterRequest] = RegisterRequest
    profile_model: type[ProfileUpdate] = ProfileUpdate
    password_change_model: type[PasswordChangeRequest] = PasswordChangeRequest
    set_password_model: type[SetPasswordRequest] = SetPasswordRequest
    email_change_model: type[EmailChangeRequest] = EmailChangeRequest
    deletion_model: type[DeletionRequest] = DeletionRequest
    invitation_create_model: type[InvitationCreate] = InvitationCreate
    passkey_login_model: type[PasskeyLoginFinish] = PasskeyLoginFinish
    # The app's answers (subclasses of the kit's), where a hook's extras ride along.
    #: The account as ``/auth/me`` and every session answer carry it: the kit's
    #: ``UserResponse`` subclass, or a model the app writes out (0.34.1: any ``BaseModel``, as
    #: ``token_model`` and ``challenge_model``: Kurvenschmiede's, for its frontend's mirror test).
    #: Its ``last_name_required`` must be ``AuthDeps.last_name_required`` (0.36), or the router
    #: refuses it when built; a model the app writes out, without the knob, answers
    #: ``name_incomplete`` its own way.
    me_model: type[BaseModel] = UserResponse
    #: ``None``: ``TokenResponse[me_model]``; an app whose ``password_changing`` answers
    #: extras declares them in its subclass. Without ``access_token``, ``refresh_token`` or
    #: ``user``, which every session answer writes, a :class:`TypeError` when built. Its
    #: ``user`` model's ``last_name_required`` must be ``AuthDeps.last_name_required`` (0.36),
    #: as ``me_model``'s must.
    token_model: type[BaseModel] | None = None
    #: The forced change's challenge: without ``challenge_token`` or the
    #: ``requires_password_change`` a client narrows ``/auth/login``'s answer on, a
    #: :class:`TypeError` when built.
    challenge_model: type[BaseModel] = PasswordChangeChallenge
    reset_state_model: type[PasswordResetState] = PasswordResetState
    invitation_check_model: type[InvitationCheck] = InvitationCheck
    invitation_accepted_model: type[InvitationAccepted] = InvitationAccepted
    invitation_row_model: type[InvitationRow] = InvitationRow
    invitation_issued_model: type[InvitationIssued] = InvitationIssued
    deletion_terms_model: type[DeletionTerms] = DeletionTerms
    deletion_result_model: type[DeletionResult] = DeletionResult
    # The app's choices.
    #: The app's languages (0.30): the sign-up's, the invitation's and the profile's locale is
    #: one of them, one refusal for the three (the field's 422, as ``ProfileUpdate`` answers
    #: it), ``de_ch`` stored as ``de-CH``. ``None``: the tag's shape only, as in 0.29. A body
    #: model whose own ``offered_locales`` disagrees is refused when the router is built.
    offered_locales: tuple[str, ...] | None = None
    #: Whether a person must give a last name (0.36, keksdose's Simple/Enhanced round):
    #: ``False`` lets the sign-up and the profile take ``""`` — set on ``register_model`` and
    #: ``profile_model`` as ``offered_locales`` is — and makes ``name_incomplete`` ask for a
    #: first name only: the answers about a person (``me_model``, ``token_model``'s ``user``,
    #: ``user_admin_router``'s ``row_model``) must say the same themselves, a subclass of the
    #: kit's with ``last_name_required = False``, or the router refuses them when built. They
    #: are not derived as the bodies are: the demo's start answers the same ``me_model``, an
    #: app's own routes its user, and a class of the same name beside the original would rename
    #: both in the OpenAPI (``…__UserResponse__1``, ``…__2``). ``True``: as in 0.35, and a
    #: model of the app's that says ``False`` is refused, so the sign-up never takes one name
    #: that the prompt then asks to complete.
    last_name_required: bool = True
    #: The app's feature levels (0.36, keksdose's ``("simple", "enhanced")``): ``PATCH /auth/me``
    #: takes ``feature_level`` as one of them, set on ``profile_model`` as ``offered_locales``
    #: is. ``None``: the app keeps no feature level, and the field is a 422.
    feature_levels: tuple[str, ...] | None = None
    #: The app's opt-in areas (0.36, keksdose's ``("shopping", "assets", "tax")``), in its order:
    #: ``feature_areas`` is a list of them, set on ``profile_model`` as ``feature_area_ids``.
    #: ``None``: the app keeps no areas, and the field is a 422.
    feature_areas: tuple[str, ...] | None = None
    #: The app's words for a kind of mail, in place of the kit's (:mod:`~eifi1_server_kit.auth.mails`).
    mail_texts: Mapping[AccountMailText | str, Mapping[str, MailText]] = field(default_factory=dict)
    #: The caller's address for the per-IP windows.
    client_address: Callable[[Request], str] = peer_address
    limiters: Callable[[Request], AuthLimiters] = app_state_limiters
    now: Clock = utc_now
    #: The per-address delay's wait, and the reset request's wait for its floor (a test passes
    #: one that records, or that moves its ``timer``).
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    #: The monotonic clock the reset request's floor is measured on (0.31,
    #: ``AccountPolicy.answer_floor``); a test passes a fake one with a fake ``sleep``.
    timer: Callable[[], float] = time.monotonic


@dataclass(frozen=True, slots=True)
class _Built:
    """What one ``AuthDeps`` builds once: its dependencies and its checked texts."""

    service: Callable[..., Awaitable[AccountService[Any, Any, Any]]]
    signed_in: Callable[..., Awaitable[SignedIn[Any]]]
    current_user: Callable[..., Awaitable[Any]]
    admin_guard: Callable[..., Awaitable[Any]]
    token_model: type[BaseModel]
    #: The bodies that carry a locale, with ``AuthDeps.offered_locales`` set on them (0.30), and
    #: (0.36) the name's and the features' knobs.
    register_model: type[RegisterRequest]
    profile_model: type[ProfileUpdate]
    invitation_create_model: type[InvitationCreate]


_BUILT: weakref.WeakKeyDictionary[AuthDeps, _Built] = weakref.WeakKeyDictionary()

#: What every session answer writes into ``token_model`` (0.34.1): a model without one of them
#: would drop it.
_SESSION_FIELDS = ("access_token", "refresh_token", "user")
#: What the forced change's answers carry in ``challenge_model``: the token the route writes, and
#: the field a client narrows ``/auth/login``'s answer on (its default ``True``).
_CHALLENGE_FIELDS = ("challenge_token", "requires_password_change")


def _answers(model: type[BaseModel], fields: tuple[str, ...], what: str) -> type[BaseModel]:
    """``model``, or a :class:`TypeError` naming the ``fields`` it lacks."""
    if missing := [name for name in fields if name not in model.model_fields]:
        raise TypeError(f"{model.__name__} lacks what {what} write: {', '.join(missing)}")
    return model


def _build(deps: AuthDeps) -> _Built:
    if (deps.passkeys is None) != (deps.relying_party is None):
        raise ValueError("auth_router: passkeys and relying_party come together, or neither")
    if (deps.two_factor is None) != (deps.secret_seal is None):
        raise ValueError("auth_router: two_factor and secret_seal come together, or neither")
    token_model = _answers(
        deps.token_model or TokenResponse[deps.me_model],  # type: ignore[name-defined]  # ty: ignore[invalid-type-form]
        _SESSION_FIELDS,
        "the session answers",
    )
    _names_as_deps(deps.me_model, deps, "AuthDeps.me_model")
    _names_as_deps(token_model.model_fields["user"].annotation, deps, "AuthDeps.token_model's user")
    _answers(deps.challenge_model, _CHALLENGE_FIELDS, "the forced change's answers")
    texts = account_mail_texts(deps.mail_texts)
    check_absent = absent_account_check(deps.hasher.hash, deps.hasher.verify)

    async def service(
        request: Request,
        users: Annotated[Any, Depends(deps.users)],
        sessions: Annotated[Any, Depends(deps.sessions)],
        tokens: Annotated[Any, Depends(deps.tokens)],
        invitations: Annotated[Any, Depends(deps.invitations)],
        log: Annotated[Any, Depends(deps.log)],
        after_commit: Annotated[Any, Depends(deps.after_commit)],
        hooks: Annotated[Any, Depends(deps.hooks)],
        passkeys: Annotated[Any, Depends(deps.passkeys or _absent)],
        two_factor: Annotated[Any, Depends(deps.two_factor or _absent)],
    ) -> AccountService[Any, Any, Any]:
        return AccountService(
            users=users,
            sessions=sessions,
            tokens=tokens,
            invitations=invitations,
            log=log,
            after_commit=after_commit,
            signer=deps.signer,
            hasher=deps.hasher,
            mailer=deps.mailer,
            policy=deps.policy,
            limiters=deps.limiters(request),
            hooks=hooks,
            passkeys=passkeys,
            relying_party=deps.relying_party,
            two_factor=two_factor,
            secret_seal=deps.secret_seal,
            mail_texts=texts,
            absent_check=check_absent,
            now=deps.now,
            sleep=deps.sleep,
            timer=deps.timer,
        )

    async def signed_in(
        accounts: Annotated[AccountService[Any, Any, Any], Depends(service)],
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> SignedIn[Any]:
        return await accounts.authenticate(credentials.credentials if credentials is not None else None)

    async def current(signed: Annotated[SignedIn[Any], Depends(signed_in)]) -> Any:
        return signed.user

    async def guard(user: Annotated[Any, Depends(current)]) -> Any:
        if user.role != deps.policy.admin_role:
            raise AuthError(AuthErrorCode.ADMIN_REQUIRED)
        return user

    offered = deps.offered_locales
    return _Built(
        service,
        signed_in,
        current,
        guard,
        token_model,
        _setting(deps.register_model, (_OFFERED_LOCALES, offered), (_LAST_NAME, deps.last_name_required)),
        _setting(
            deps.profile_model,
            (_OFFERED_LOCALES, offered),
            (_LAST_NAME, deps.last_name_required),
            (_FEATURE_LEVELS, deps.feature_levels),
            (_FEATURE_AREAS, deps.feature_areas),
        ),
        _offering(deps.invitation_create_model, offered),
    )


@dataclass(frozen=True, slots=True)
class _Knob:
    """One of ``AuthDeps``' choices that the router sets on a model's class variable."""

    #: The ``AuthDeps`` field.
    choice: str
    #: The class variable it sets (``feature_areas`` is ``ProfileUpdate.feature_area_ids``,
    #: beside the field of that name).
    knob: str
    #: What both read while the app says nothing.
    unset: object
    #: Whether a model may say otherwise while ``AuthDeps`` says nothing. ``offered_locales``
    #: may (0.30: the app's own body checks its own list); ``last_name_required`` may not, or
    #: the sign-up would take one name and the prompt ask for the other at every sign-in.
    own_choice: bool = True


_OFFERED_LOCALES = _Knob("offered_locales", "offered_locales", None)
_LAST_NAME = _Knob("last_name_required", "last_name_required", True, own_choice=False)
_FEATURE_LEVELS = _Knob("feature_levels", "feature_levels", None)
_FEATURE_AREAS = _Knob("feature_areas", "feature_area_ids", None)


def _as_said(value: object) -> object:
    """A knob's value as ``AuthDeps`` holds it: a list as a tuple."""
    return tuple(value) if isinstance(value, list | tuple) else value


def _setting[ModelT: BaseModel](model: type[ModelT], *choices: tuple[_Knob, object]) -> type[ModelT]:
    """``model`` with ``AuthDeps``' choices on its knobs (0.30's ``offered_locales``; 0.36's
    ``last_name_required``, ``feature_levels`` and ``feature_area_ids``): the app's own
    subclass as it is when it already says the same, a subclass with the knobs set when it
    says nothing, and a :class:`ValueError` when it says otherwise. A choice ``AuthDeps``
    leaves unset leaves the model's own (but :attr:`_Knob.own_choice`)."""
    namespace: dict[str, object] = {}
    for knob, value in choices:
        own = _as_said(getattr(model, knob.knob, knob.unset))
        if value == knob.unset and (knob.own_choice or own == knob.unset):
            continue
        if own == knob.unset:
            namespace[knob.knob] = value
        elif own != value:
            raise ValueError(f"{model.__name__}.{knob.knob} {own} disagrees with AuthDeps.{knob.choice} {value}")
    if not namespace:
        return model
    namespace.update(__module__=model.__module__, __qualname__=model.__qualname__, __doc__=model.__doc__)
    # new_class, not type(): the class goes through Pydantic's metaclass like a written one.
    return cast("type[ModelT]", types.new_class(model.__name__, (model,), exec_body=lambda ns: ns.update(namespace)))


def _offering[ModelT: BaseModel](model: type[ModelT], offered: tuple[str, ...] | None) -> type[ModelT]:
    """``model`` checking its locale against ``offered`` (0.30): the app's own subclass as it
    is when it already says the same, a subclass with the knob set when it says nothing."""
    return _setting(model, (_OFFERED_LOCALES, offered))


def _names_as_deps(model: object, deps: AuthDeps, what: str) -> None:
    """An answer about a person (``me_model``, the ``user`` in ``token_model``, the roster's
    row) says what ``deps.last_name_required`` says (0.36), or a :class:`ValueError` naming it.
    Checked, never derived as the bodies are: the same model is answered elsewhere too (the
    demo's start, an app's own routes), and a subclass of the same name beside it would rename
    both in the OpenAPI. A model without the knob (one the app wrote out, ``Any``) answers
    ``name_incomplete`` its own way."""
    required = deps.last_name_required
    own = getattr(model, "last_name_required", required)
    if own != required:
        name = getattr(model, "__name__", model)
        raise ValueError(
            f"{what} {name}.last_name_required {own} disagrees with AuthDeps.last_name_required {required}: "
            f"answer a subclass that sets last_name_required = {required}"
        )


def _built(deps: AuthDeps) -> _Built:
    found = _BUILT.get(deps)
    if found is None:
        found = _BUILT[deps] = _build(deps)
    return found


def account_service(deps: AuthDeps) -> Callable[..., Awaitable[AccountService[Any, Any, Any]]]:
    """The dependency answering this request's :class:`~eifi1_server_kit.auth.service.AccountService`,
    for an app's own routes beside the kit's (keksdose's private mode)."""
    return _built(deps).service


def current_user(deps: AuthDeps) -> Callable[..., Awaitable[Any]]:
    """The dependency answering the signed-in account (the app's row): ``401 not_signed_in``
    without a usable bearer token, ``401 session_ended`` once its session is over, or the
    ``bind`` hook's refusal. The same callable for the same ``deps``."""
    return _built(deps).current_user


def admin_guard(deps: AuthDeps) -> Callable[..., Awaitable[Any]]:
    """:func:`current_user`, and ``403 admin_required`` unless the account holds
    ``policy.admin_role``. The same callable for the same ``deps``."""
    return _built(deps).admin_guard


_NOT_INSTALLED = (
    "the app's account layer is not installed: call install_account_layer(app, deps) where the app "
    "is built, before it serves (eifi1_server_kit.auth.router)"
)


async def app_current_user(
    _credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> Any:
    """The signed-in account, for a router an app makes when its module is imported — before
    its ``AuthDeps`` exist, so :func:`current_user` cannot be called yet (0.32,
    Kurvenschmiede's gap 1). ``Depends(app_current_user)`` there, and
    :func:`install_account_layer` binds it to the app's ``current_user(deps)``; unbound, it
    raises :class:`RuntimeError` naming the missing call.

    It takes the kit's bearer scheme itself, unused: ``dependency_overrides`` do not reach
    ``app.openapi()``, which reads this function's own dependencies, so a route on it declares
    the bearer as the kit's routes do (Kurvenschmiede's S1)."""
    raise RuntimeError(_NOT_INSTALLED)


async def app_admin(
    _credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> Any:
    """:func:`admin_guard`'s account, for an import-time router (:func:`app_current_user`),
    declaring the bearer as it does."""
    raise RuntimeError(_NOT_INSTALLED)


async def app_account_service() -> AccountService[Any, Any, Any]:
    """This request's :class:`~eifi1_server_kit.auth.service.AccountService`, for an
    import-time router (:func:`app_current_user`)."""
    raise RuntimeError(_NOT_INSTALLED)


async def app_feedback_actor(request: Request, user: Annotated[Any, Depends(app_current_user)]) -> FeedbackActor:
    """The signed-in account as the feedback router's actor (0.32, Staunlabor's pilot):
    ``FeedbackDeps(actor=app_feedback_actor)``. A module-level dependency, so FastAPI resolves
    it under ``from __future__ import annotations`` too, where a closure over
    ``current_user(deps)`` left the feedback routes out of ``app.openapi()``. Admin is
    ``policy.admin_role``; the name is :func:`~eifi1_server_kit.auth.full_name` in the
    account's language. Needs :func:`install_account_layer`."""
    deps: AuthDeps = request.app.state.account_deps
    name = full_name(user.first_name, user.last_name, user.locale)
    return FeedbackActor(
        id=user.id,
        email=user.email,
        display_name=name or None,
        is_admin=user.role == deps.policy.admin_role,
        is_demo=bool(getattr(user, "is_demo", False)),
        role=user.role,
    )


def install_account_layer(app: Any, deps: AuthDeps) -> None:
    """Bind the import-time placeholders — :func:`app_current_user`, :func:`app_admin`,
    :func:`app_account_service` — to ``deps``, through the app's ``dependency_overrides``,
    and keep ``deps`` on ``app.state.account_deps``. Call it once where the app is built,
    beside mounting :func:`auth_router` (0.32)::

        deps = AuthDeps(...)
        app.include_router(auth_router(deps), prefix="/api/v1")
        install_account_layer(app, deps)

    A test that builds its own app calls it on that app too."""
    app.state.account_deps = deps
    app.dependency_overrides[app_current_user] = current_user(deps)
    app.dependency_overrides[app_admin] = admin_guard(deps)
    app.dependency_overrides[app_account_service] = account_service(deps)


def _guards(deps: AuthDeps, what: str) -> list[Any]:
    return [Depends(deps.demo_guard(what))] if deps.demo_guard is not None else []


def _device(request: Request) -> str | None:
    agent = request.headers.get("user-agent")
    return agent[:_DEVICE_LENGTH] if agent else None


def auth_router(deps: AuthDeps, *, prefix: str = "/auth", tags: Sequence[str] = ("auth",)) -> APIRouter:
    """The account routes (§12.1), on ``DeferredRouter(prefix=prefix, tags=tags)``: sign-up and
    sign-in with its forced change, the refresh, the sessions, ``/me`` and its settings
    (password, address, deletion, export), the mailed links (verification, reset,
    invitations), with ``deps.passkeys`` the passkey routes, and with ``deps.two_factor`` the
    two-factor routes (0.32). ``/sessions/current`` comes before ``/sessions/{session_id}``.
    Raises :class:`ValueError` for a ``passkeys`` without a ``relying_party``, a ``two_factor``
    without a ``secret_seal`` (or the reverse of either), for an app mail table the kit
    cannot fill, and for a body or an answer of the app's whose knob disagrees with
    ``AuthDeps`` (``offered_locales``; 0.36: ``last_name_required``, ``feature_levels``,
    ``feature_areas``)."""
    built = _built(deps)
    token_model = built.token_model
    challenge_model = deps.challenge_model
    me_model = deps.me_model
    Accounts = Annotated[AccountService[Any, Any, Any], Depends(built.service)]  # noqa: N806
    Signed = Annotated[SignedIn[Any], Depends(built.signed_in)]  # noqa: N806
    User = Annotated[Any, Depends(built.current_user)]  # noqa: N806
    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(account_request_window(deps))])

    async def session_answer(accounts: AccountService[Any, Any, Any], issued: IssuedSession[Any]) -> BaseModel:
        me = await accounts.me(issued.user, me_model)
        return token_model.model_validate(
            {"access_token": issued.access_token, "refresh_token": issued.refresh_token, "user": me, **issued.extras}
        )

    async def sign_in_answer(
        accounts: AccountService[Any, Any, Any],
        outcome: IssuedSession[Any] | ChallengeIssued[Any] | TwoFactorChallengeIssued[Any],
    ) -> BaseModel:
        if isinstance(outcome, TwoFactorChallengeIssued):
            return TwoFactorChallenge(challenge_token=outcome.challenge_token)
        if isinstance(outcome, ChallengeIssued):
            return challenge_model.model_validate({"challenge_token": outcome.challenge_token, **outcome.extras})
        return await session_answer(accounts, outcome)

    register_model = built.register_model

    @router.post("/register", response_model=token_model, status_code=status.HTTP_201_CREATED)
    async def register(payload: register_model, request: Request, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """Sign up (§4.2–§4.4), signed in on the answer."""
        issued = await accounts.register(payload, ip=deps.client_address(request), device=_device(request))
        return await session_answer(accounts, issued)

    login_answers: Any = token_model | challenge_model
    if deps.two_factor is not None:
        login_answers = login_answers | TwoFactorChallenge

    @router.post("/login", response_model=login_answers)
    async def login(payload: LoginRequest, request: Request, accounts: Accounts) -> BaseModel:
        """Sign in (§5.1): a session, the forced change's challenge, or the code's."""
        outcome = await accounts.login(payload, ip=deps.client_address(request), device=_device(request))
        return await sign_in_answer(accounts, outcome)

    set_password_model = deps.set_password_model

    @router.post("/login/set-password", response_model=token_model)
    async def set_password(payload: set_password_model, request: Request, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """The forced change, from the sign-in's challenge; then a session."""
        issued = await accounts.set_password(payload, ip=deps.client_address(request), device=_device(request))
        return await session_answer(accounts, issued)

    @router.post("/refresh", response_model=token_model)
    async def refresh(payload: RefreshRequest, request: Request, accounts: Accounts) -> BaseModel:
        """Renew the session (§11): every refusal ``401 session_ended``."""
        return await session_answer(accounts, await accounts.refresh(payload, ip=deps.client_address(request)))

    @router.post(
        "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=_guards(deps, "signing out everywhere")
    )
    async def logout(user: User, accounts: Accounts) -> Response:
        """Sign out everywhere: every session ends, this one included (§6.3)."""
        await accounts.logout_everywhere(user)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get("/sessions", response_model=list[SessionInfo])
    async def list_sessions(signed: Signed, accounts: Accounts) -> list[SessionInfo]:
        """The account's live sessions, the caller's marked ``current``."""
        return await accounts.sessions_of(signed)

    @router.delete("/sessions/current", status_code=status.HTTP_204_NO_CONTENT)
    async def end_current_session(
        accounts: Accounts, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
    ) -> Response:
        """End this device's session (§6.3) — also ``204`` when it had already ended."""
        await accounts.end_session(credentials.credentials if credentials is not None else None)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def end_session(session_id: str, signed: Signed, accounts: Accounts) -> Response:
        """End one of the account's own sessions (kastlan's device list)."""
        await accounts.end_device(signed, session_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get("/me", response_model=me_model)
    async def me(user: User, accounts: Accounts) -> BaseModel:
        """The account (§6.1): the shell reads it here, never from the token."""
        return await accounts.me(user, me_model)

    profile_model = built.profile_model

    @router.patch("/me", response_model=me_model)
    async def update_me(payload: profile_model, user: User, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """The name, the language, the text size, the contrast, the device's zone, and (0.36)
        the feature level and areas where the app has them."""
        return await accounts.me(await accounts.update_profile(user, payload), me_model)

    password_change_model = deps.password_change_model

    @router.post("/me/password", response_model=token_model, dependencies=_guards(deps, "changing the password"))
    async def change_password(payload: password_change_model, signed: Signed, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """A new password: every other session ends, the caller's goes on with a fresh pair."""
        return await session_answer(accounts, await accounts.change_password(signed, payload))

    @router.get("/me/email", response_model=EmailChangeState)
    async def email_state(user: User, accounts: Accounts) -> EmailChangeState:
        """The address, and the change it waits on."""
        return await accounts.email_state(user)

    email_change_model = deps.email_change_model
    address_guards = _guards(deps, "changing the sign-in address")

    @router.post(
        "/me/email",
        response_model=EmailChangeState,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=address_guards,
    )
    async def request_email_change(payload: email_change_model, user: User, accounts: Accounts) -> EmailChangeState:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """A new address: a link to it, a notice to the old one; nothing changes yet."""
        body = cast(EmailChangeRequest, payload)
        return await accounts.request_email_change(user, body.new_email, body.password)

    @router.post("/me/email/resend", response_model=EmailChangeState, dependencies=address_guards)
    async def resend_email_change(user: User, accounts: Accounts) -> EmailChangeState:
        """A new link for the pending change."""
        return await accounts.resend_email_change(user)

    @router.delete("/me/email", status_code=status.HTTP_204_NO_CONTENT, dependencies=address_guards)
    async def cancel_email_change(user: User, accounts: Accounts) -> Response:
        """Drop the pending change."""
        await accounts.cancel_email_change(user)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post("/me/email/confirm", response_model=EmailChangeConfirmed)
    async def confirm_email_change(
        payload: EmailChangeConfirm, request: Request, accounts: Accounts
    ) -> EmailChangeConfirmed:
        """Open the change's link, anonymously: the address switches, the sessions stay."""
        return await accounts.confirm_email_change(payload.token, ip=deps.client_address(request))

    deletion_terms_model = deps.deletion_terms_model

    @router.get("/me/deletion", response_model=deletion_terms_model)
    async def deletion_terms(user: User, accounts: Accounts) -> BaseModel:
        """What deleting the account would do, said before it is asked for."""
        return deletion_terms_model.model_validate(await accounts.deletion_terms(user))

    deletion_model = deps.deletion_model
    deletion_result_model = deps.deletion_result_model

    @router.post(
        "/me/deletion",
        response_model=deletion_result_model,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=_guards(deps, "deleting the account"),
    )
    async def request_deletion(payload: deletion_model, user: User, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """Delete the account: deactivated now, erased later (user-admin §6.4)."""
        body = cast(DeletionRequest, payload)
        done = await accounts.request_deletion(user, body.password, body.confirm_email)
        return deletion_result_model.model_validate(done)

    @router.get(
        "/me/export",
        response_class=Response,
        responses={200: {"content": {"application/json": {}}, "description": "The account export, as a download"}},
        dependencies=_guards(deps, "the account export"),
    )
    async def export_account(user: User, accounts: Accounts) -> Response:
        """The account's data as one JSON download in the kit's envelope (user-admin §6.5)."""
        envelope = await accounts.export(user)
        filename = export_filename(deps.policy.app, deps.now())
        return Response(
            content=json.dumps(jsonable_encoder(envelope), ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )

    @router.post("/verify-email", response_model=EmailVerificationStatus)
    async def verify_email(payload: TokenRequest, request: Request, accounts: Accounts) -> EmailVerificationStatus:
        """Redeem a verification link, anonymously, by POST (§7)."""
        return await accounts.verify_email(payload.token, ip=deps.client_address(request))

    @router.post("/resend-verification", response_model=EmailVerificationStatus)
    async def resend_verification(user: User, accounts: Accounts) -> EmailVerificationStatus:
        """Send the verification mail again; ``503 mail_not_sent`` when it could not go."""
        return await accounts.resend_verification(user)

    @router.post("/password-reset/request", status_code=status.HTTP_204_NO_CONTENT)
    async def request_password_reset(payload: PasswordResetRequest, request: Request, accounts: Accounts) -> Response:
        """Mail a reset link: always ``204``, account or not."""
        await accounts.request_password_reset(payload, ip=deps.client_address(request))
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    reset_state_model = deps.reset_state_model

    @router.post("/password-reset/check", response_model=reset_state_model)
    async def check_password_reset(payload: TokenRequest, request: Request, accounts: Accounts) -> BaseModel:
        """Is this reset link still good? Without spending it."""
        user, extras = await accounts.check_password_reset(payload.token, ip=deps.client_address(request))
        return reset_state_model.model_validate({"email": user.email, **extras})

    @router.post("/password-reset/confirm", response_model=reset_state_model)
    async def confirm_password_reset(payload: PasswordResetConfirm, request: Request, accounts: Accounts) -> BaseModel:
        """Set the new password and end every session; no tokens (§6.3)."""
        user, extras = await accounts.confirm_password_reset(payload, ip=deps.client_address(request))
        return reset_state_model.model_validate({"email": user.email, **extras})

    invitation_check_model = deps.invitation_check_model

    @router.post("/invitations/check", response_model=invitation_check_model)
    async def check_invitation(payload: TokenRequest, request: Request, accounts: Accounts) -> BaseModel:
        """What an invitation is for, without spending it (§4.4)."""
        invitation, exists, extras = await accounts.check_invitation(payload.token, ip=deps.client_address(request))
        return invitation_check_model.model_validate(
            {
                "email": invitation.email,
                "expires_at": invitation.expires_at,
                "account_exists": exists,
                "role": invitation.role,
                **extras,
            }
        )

    invitation_accepted_model = deps.invitation_accepted_model

    @router.post(
        "/invitations/accept", response_model=invitation_accepted_model, dependencies=_guards(deps, "invitations")
    )
    async def accept_invitation(payload: TokenRequest, request: Request, user: User, accounts: Accounts) -> BaseModel:
        """An existing account takes up an invitation (§4.4)."""
        invitation, extras = await accounts.accept_invitation(user, payload.token, ip=deps.client_address(request))
        return invitation_accepted_model.model_validate({"email": invitation.email, "role": invitation.role, **extras})

    if deps.passkeys is not None:
        _passkey_routes(router, deps, Accounts, User, sign_in_answer)
    if deps.two_factor is not None:
        _two_factor_routes(router, deps, Accounts, User, sign_in_answer, token_model | challenge_model)
    return router


def _two_factor_routes(
    router: APIRouter,
    deps: AuthDeps,
    Accounts: Any,  # noqa: N803
    User: Any,  # noqa: N803
    sign_in_answer: Callable[..., Awaitable[BaseModel]],
    answers: Any,
) -> None:
    """The two-factor routes (0.32, keksdose's KG-1), on ``router``: the sign-in's code step
    and the account's setup, confirmation and switching off, each of the last three behind
    the app's demo guard."""
    guards = _guards(deps, "two-factor authentication")

    @router.post("/login/2fa", response_model=answers)
    async def login_two_factor(payload: TwoFactorLogin, request: Request, accounts: Accounts) -> BaseModel:
        """The sign-in's code: a session, or the forced change's challenge after it."""
        outcome = await accounts.login_two_factor(payload, ip=deps.client_address(request), device=_device(request))
        return await sign_in_answer(accounts, outcome)

    @router.post("/me/2fa/setup", response_model=TwoFactorSetup, dependencies=guards)
    async def begin_two_factor(payload: TwoFactorSetupRequest, user: User, accounts: Accounts) -> TwoFactorSetup:
        """A new secret, pending until a code from it confirms it; the password every time."""
        result: TwoFactorSetup = await accounts.begin_two_factor(user, payload)
        return result

    @router.get("/me/2fa", response_model=TwoFactorStatus)
    async def two_factor_status(user: User, accounts: Accounts) -> TwoFactorStatus:
        """On or off, and the backup codes left (0.32)."""
        result: TwoFactorStatus = await accounts.two_factor_status(user)
        return result

    @router.post("/me/2fa/enable", response_model=TwoFactorEnabled, dependencies=guards)
    async def enable_two_factor(payload: TwoFactorConfirm, user: User, accounts: Accounts) -> TwoFactorEnabled:
        """A code from the pending secret: it signs in from now on; the backup codes, once."""
        result: TwoFactorEnabled = await accounts.enable_two_factor(user, payload)
        return result

    @router.post("/me/2fa/backup-codes", response_model=TwoFactorEnabled, dependencies=guards)
    async def renew_backup_codes(
        payload: TwoFactorBackupCodesRequest, user: User, accounts: Accounts
    ) -> TwoFactorEnabled:
        """A new set of backup codes behind the password; the old ones end (0.32)."""
        result: TwoFactorEnabled = await accounts.renew_backup_codes(user, payload)
        return result

    @router.post("/me/2fa/disable", status_code=status.HTTP_204_NO_CONTENT, dependencies=guards)
    async def disable_two_factor(payload: TwoFactorDisableRequest, user: User, accounts: Accounts) -> Response:
        """The password and a live code: two-factor sign-in off, its secrets gone."""
        await accounts.disable_two_factor(user, payload)
        return Response(status_code=status.HTTP_204_NO_CONTENT)


def _passkey_routes(
    router: APIRouter,
    deps: AuthDeps,
    Accounts: Any,  # noqa: N803
    User: Any,  # noqa: N803
    sign_in_answer: Callable[..., Awaitable[BaseModel]],
) -> None:
    """The passkey routes (§12.5 item 8), on ``router``."""
    token_model = _built(deps).token_model
    passkey_guards = _guards(deps, "passkeys")

    @router.post("/passkey/register/begin", response_model=PasskeyOptions, dependencies=passkey_guards)
    async def begin_passkey_registration(
        payload: PasskeyRegistrationBegin, user: User, accounts: Accounts
    ) -> PasskeyOptions:
        """The current password, then the options for ``navigator.credentials.create``."""
        result: PasskeyOptions = await accounts.begin_passkey_registration(user, payload)
        return result

    @router.post(
        "/passkey/register/finish",
        response_model=PasskeyResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=passkey_guards,
    )
    async def finish_passkey_registration(
        payload: PasskeyRegistrationFinish, user: User, accounts: Accounts
    ) -> PasskeyResponse:
        """The authenticator's answer: the passkey added, the address told."""
        return PasskeyResponse.model_validate(await accounts.finish_passkey_registration(user, payload))

    @router.post("/passkey/login/begin", response_model=PasskeyOptions)
    async def begin_passkey_login(accounts: Accounts) -> PasskeyOptions:
        """The options for ``navigator.credentials.get``: usernameless."""
        result: PasskeyOptions = await accounts.begin_passkey_login()
        return result

    passkey_login_model = deps.passkey_login_model

    @router.post("/passkey/login/finish", response_model=token_model | deps.challenge_model)
    async def finish_passkey_login(payload: passkey_login_model, request: Request, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """Sign in with a passkey: a session, or the forced change's challenge."""
        outcome = await accounts.finish_passkey_login(payload, ip=deps.client_address(request), device=_device(request))
        return await sign_in_answer(accounts, outcome)

    @router.get("/passkeys", response_model=list[PasskeyResponse])
    async def list_passkeys(user: User, accounts: Accounts) -> list[PasskeyResponse]:
        """The account's passkeys, oldest first."""
        return [PasskeyResponse.model_validate(row) for row in await accounts.passkeys_of(user)]

    @router.patch("/passkeys/{passkey_id}", response_model=PasskeyResponse, dependencies=passkey_guards)
    async def rename_passkey(
        passkey_id: int, payload: PasskeyRename, user: User, accounts: Accounts
    ) -> PasskeyResponse:
        """Rename one of the account's passkeys."""
        return PasskeyResponse.model_validate(await accounts.rename_passkey(user, passkey_id, payload.name))

    @router.delete("/passkeys/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=passkey_guards)
    async def delete_passkey(passkey_id: int, user: User, accounts: Accounts) -> Response:
        """Delete one of the account's passkeys, the last one included."""
        await accounts.remove_passkey(user, passkey_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)


def invitations_admin_router(
    deps: AuthDeps,
    *,
    prefix: str = "/admin/invitations",
    tags: Sequence[str] = ("admin",),
    guard: Callable[..., Any] | None = None,
) -> APIRouter:
    """The admin's invitation routes (user-admin §5; §12.6: an invitation-only app lets
    nobody in without them): ``GET ""`` the list, ``POST ""`` a new one, ``POST
    /{invitation_id}/resend``, ``DELETE /{invitation_id}``. Every route is behind ``guard``,
    the kit's :func:`admin_guard` unless the app passes its own (its route walks find their
    own name). Each mail goes after the commit; the answer carries the link once while mail
    goes to the console (§12.5 item 11)."""
    built = _built(deps)
    Accounts = Annotated[AccountService[Any, Any, Any], Depends(built.service)]  # noqa: N806
    Admin = Annotated[Any, Depends(built.current_user)]  # noqa: N806
    guards = [Depends(guard or built.admin_guard)]
    row_model = deps.invitation_row_model
    issued_model = deps.invitation_issued_model
    create_model = built.invitation_create_model
    show_link = deps.mail_backend == MAIL_BACKEND_CONSOLE
    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(account_request_window(deps))])

    def issued(fields: Mapping[str, Any]) -> BaseModel:
        return issued_model.model_validate({**fields, "mail_backend": deps.mail_backend})

    @router.get("", response_model=list[row_model], dependencies=guards)  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
    async def list_invitations(accounts: Accounts) -> list[BaseModel]:
        """Every invitation not accepted (and the accepted ones with
        ``AccountPolicy.list_accepted_invitations``), newest first; never a link."""
        return [row_model.model_validate(fields) for fields in await accounts.invitation_rows()]

    @router.post("", response_model=issued_model, status_code=status.HTTP_201_CREATED, dependencies=guards)
    async def create_invitation(payload: create_model, admin: Admin, accounts: Accounts) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """Invite an address, in the invitee's language."""
        return issued(await accounts.create_invitation(admin, payload, show_link=show_link))

    @router.post("/{invitation_id}/resend", response_model=issued_model, dependencies=guards)
    async def resend_invitation(invitation_id: int, admin: Admin, accounts: Accounts) -> BaseModel:
        """A new link and 14 more days; the old link dead."""
        return issued(await accounts.resend_invitation(admin, invitation_id, show_link=show_link))

    @router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=guards)
    async def revoke_invitation(invitation_id: int, admin: Admin, accounts: Accounts) -> Response:
        """Withdraw an open or expired invitation."""
        await accounts.revoke_invitation(admin, invitation_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
