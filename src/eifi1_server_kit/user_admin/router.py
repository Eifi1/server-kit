"""The admin's routes as a router factory: ``user_admin_router(UserAdminDeps(...))``.

Layer 2 (``docs/auth-harmonization.md`` §12.3–§12.4, ``docs/user-admin-harmonization.md``
§3–§6, ``docs/admin-harmonization.md`` §2.4, §9.2 in ``Eifi1/ui-kit``), behind the ``fastapi``
extra, beside :func:`~eifi1_server_kit.auth.router.auth_router` and on its ``AuthDeps``: the
same stores, the same :func:`~eifi1_server_kit.auth.router.current_user` and, unless the app
passes its own, the same :func:`~eifi1_server_kit.auth.router.admin_guard` — the guard is on
the router, so a route added here cannot forget it. An app with the global scope mounts it as::

    admin = UserAdminDeps(
        auth=deps,                       # the app's AuthDeps
        roster=roster_store,             # a dependency: SqlRosterStore(session, User)
        hooks=admin_hooks,               # a dependency answering UserAdminHooks
        feedback=feedback_service,       # optional: the erasure anonymises the person's feedback
        policy=AdminPolicy(review_locales=UI_LOCALE_CODES, review_areas=REVIEW_AREAS),
    )
    app.include_router(user_admin_router(admin), prefix="/api/v1")
    app.include_router(invitations_admin_router(deps), prefix="/api/v1")  # 0.29's, the same guard

kastlan (later) mounts it twice: its company admin with ``scope=`` its company scope,
``guard=`` its company-admin check and ``role_sets=True``, and its platform with the global
scope under ``prefix="/platform"``.

**Every refusal is coded** (§12.5 item 3), answered by
:func:`~eifi1_server_kit.errors.install_contract_error_handlers`; the limits are the app's
``AuthLimiters`` on ``app.state``.

No ``from __future__ import annotations`` here, on purpose: the endpoints' parameter types
are the app's models, closed over in the factory.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, create_model

from eifi1_server_kit.auth.router import (
    AuthDeps,
    _names_as_deps,
    account_request_window,
    account_service,
    admin_guard,
    current_user,
)
from eifi1_server_kit.auth.service import AccountService
from eifi1_server_kit.mail import MailTestResult
from eifi1_server_kit.user_admin.attention import AdminAttention
from eifi1_server_kit.user_admin.deletion import DeletionMode
from eifi1_server_kit.user_admin.roster import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from eifi1_server_kit.user_admin.schemas import (
    SUMMARY_ACTIVE_ADMINS,
    ActionConfirmation,
    ActiveChange,
    AdminActionPage,
    AdminActionRow,
    AdminUserRow,
    AdminUserRowBase,
    ErasureResult,
    MailBackendInfo,
    MailRequest,
    MailResult,
    ReviewerResult,
    ReviewerUpdate,
    RoleChange,
    RolesChange,
    UserListResponse,
)
from eifi1_server_kit.user_admin.scope import GlobalScope
from eifi1_server_kit.user_admin.service import AdminPolicy, UserAdminHooks, UserAdminService

try:
    from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.user_admin.router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["UserAdminDeps", "no_admin_hooks", "user_admin_router"]


async def no_admin_hooks() -> UserAdminHooks[Any]:
    """``UserAdminDeps.hooks``' default: no hook at all."""
    return UserAdminHooks()


async def _absent() -> None:
    """A dependency the app did not give."""
    return None


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class UserAdminDeps:
    """What an app hands :func:`user_admin_router` (§12.3–§12.4): its ``AuthDeps``, the
    roster or a scope, its hooks, and the models it extends."""

    #: The account layer's: the stores, the signer, the mailer and its ``mail_backend``, the
    #: policy (``admin_role``, ``default_role``, ``deletion_mode``), the limiters and the clock.
    auth: AuthDeps
    #: A dependency answering the :class:`~eifi1_server_kit.user_admin.ports.RosterStore` on
    #: the request's session: the global scope reads it (``SqlRosterStore`` on ``[sql]``).
    roster: Callable[..., Any] | None = None
    #: A dependency answering the request's
    #: :class:`~eifi1_server_kit.user_admin.scope.AdminScope`; ``None``: the global scope over
    #: ``auth.users`` and ``roster`` (§12.4).
    scope: Callable[..., Any] | None = None
    #: A dependency answering the request's
    #: :class:`~eifi1_server_kit.user_admin.service.UserAdminHooks`.
    hooks: Callable[..., Any] = no_admin_hooks
    #: A dependency answering the app's ``FeedbackService`` on the request's session: the
    #: operator's erasure anonymises the person's feedback through it. ``None``: no feedback.
    feedback: Callable[..., Any] | None = None
    #: The router's guard; ``None``: ``admin_guard(auth)``. Pass the same to
    #: ``invitations_admin_router(auth, guard=…)``.
    guard: Callable[..., Any] | None = None
    policy: AdminPolicy = field(default_factory=AdminPolicy)
    #: Roles as a set (kastlan's company admin): ``PUT /users/{id}/roles {roles}`` in place of
    #: ``POST /users/{id}/role {role}``, logged ``{added, removed}``.
    role_sets: bool = False
    # The app's answers and bodies (subclasses of the kit's).
    #: The roster's row: an :class:`AdminUserRow` subclass, or (0.32) an
    #: :class:`AdminUserRowBase` one, which answers no ``display_name`` (auth §3.2). Its
    #: ``last_name_required`` must be ``auth.last_name_required`` (0.36), as ``me_model``'s must,
    #: or the router refuses it when built.
    row_model: type[AdminUserRowBase] = AdminUserRow
    action_row_model: type[AdminActionRow] = AdminActionRow
    attention_model: type[AdminAttention] = AdminAttention
    erasure_result_model: type[ErasureResult] = ErasureResult
    active_change_model: type[ActiveChange] = ActiveChange
    role_change_model: type[RoleChange] = RoleChange
    roles_change_model: type[RolesChange] = RolesChange
    mail_request_model: type[MailRequest] = MailRequest
    #: The roster's ``summary`` as the app's model (0.32, keksdose's install-wide counts from
    #: ``UserAdminHooks.summary``), so the OpenAPI types it; it declares the kit's
    #: ``active_admins`` too. ``None``: the summary is a plain mapping, as before.
    summary_model: type[BaseModel] | None = None
    #: The app's own roster filters (0.32, keksdose's plan, privacy mode and dates): ``GET
    #: /admin/users`` alone takes its fields as query parameters, and the roster store's
    #: ``page`` gets the instance as ``filters``. Its fields never name the kit's parameters,
    #: and it does not forbid extra fields (the kit's parameters are in the same query).
    #: ``None``: no ``filters`` is passed, so a store without the parameter keeps working.
    roster_query_model: type[BaseModel] | None = None


def _global_scope(deps: UserAdminDeps, roster: Callable[..., Any]) -> Callable[..., Any]:
    auth = deps.auth
    grantable = deps.policy.grantable_roles(auth.policy)

    async def scope(
        users: Annotated[Any, Depends(auth.users)], store: Annotated[Any, Depends(roster)]
    ) -> GlobalScope[Any]:
        return GlobalScope(
            users=users,
            roster=store,
            admin_role=auth.policy.admin_role,
            reviewer_role=deps.policy.reviewer_role,
            grantable=grantable,
        )

    return scope


def _service(deps: UserAdminDeps) -> Callable[..., Any]:
    auth = deps.auth
    if deps.scope is not None:
        scope_of = deps.scope
    elif deps.roster is not None:
        scope_of = _global_scope(deps, deps.roster)
    else:
        raise ValueError("user_admin_router: the global scope reads a roster (UserAdminDeps.roster), or pass a scope")

    async def service(
        request: Request,
        accounts: Annotated[AccountService[Any, Any, Any], Depends(account_service(auth))],
        users: Annotated[Any, Depends(auth.users)],
        log: Annotated[Any, Depends(auth.log)],
        invitations: Annotated[Any, Depends(auth.invitations)],
        scope: Annotated[Any, Depends(scope_of)],
        hooks: Annotated[Any, Depends(deps.hooks)],
        feedback: Annotated[Any, Depends(deps.feedback or _absent)],
    ) -> UserAdminService[Any]:
        return UserAdminService(
            accounts=accounts,
            scope=scope,
            users=users,
            log=log,
            invitations=invitations,
            mailer=auth.mailer,
            mail_backend=auth.mail_backend,
            account_policy=auth.policy,
            policy=deps.policy,
            limiters=auth.limiters(request),
            hooks=hooks,
            feedback=feedback,
            role_sets=deps.role_sets,
            row_model=deps.row_model,
            action_row_model=deps.action_row_model,
            now=auth.now,
        )

    return service


#: The query parameters of ``GET /admin/users`` the kit reads itself.
_ROSTER_PARAMETERS = frozenset({"limit", "offset", "sort", "q", "role", "state"})


def _list_model(row_model: type[BaseModel], summary_model: type[BaseModel] | None) -> type[BaseModel]:
    """``UserListResponse[row_model]``, its ``summary`` typed as ``summary_model`` when the app
    has one (which must declare the kit's ``active_admins``)."""
    list_model: type[BaseModel] = UserListResponse[row_model]  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
    if summary_model is None:
        return list_model
    if SUMMARY_ACTIVE_ADMINS not in summary_model.model_fields:
        raise ValueError(
            f"UserAdminDeps.summary_model {summary_model.__name__} lacks the kit's {SUMMARY_ACTIVE_ADMINS!r}"
        )
    return create_model(
        f"UserListResponse[{row_model.__name__}, {summary_model.__name__}]",
        __base__=list_model,
        summary=(summary_model | None, None),  # type: ignore[arg-type]  # ty: ignore[invalid-type-form]
    )


async def _no_filters() -> None:
    """``GET /admin/users`` without the app's own filters."""
    return None


def _roster_filters(model: type[BaseModel] | None) -> Callable[..., Any]:
    """The dependency reading the app's filters off the query (FastAPI's query model, alone in
    its own dependency so its fields are flattened into parameters); without a model, none."""
    if model is None:
        return _no_filters
    names = {each for name, info in model.model_fields.items() for each in (name, info.alias) if each}
    if clash := sorted(names & _ROSTER_PARAMETERS):
        raise ValueError(
            f"UserAdminDeps.roster_query_model {model.__name__} names the kit's roster parameters: "
            + ", ".join(repr(name) for name in clash)
        )

    async def roster_filters(filters: Annotated[model, Query()]) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        found: BaseModel = filters  # ty: ignore[invalid-assignment] — model is not None here
        return found

    return roster_filters


def user_admin_router(deps: UserAdminDeps, *, prefix: str = "/admin", tags: Sequence[str] = ("admin",)) -> APIRouter:
    """The admin's routes (§12.1), every one behind the guard, on
    ``DeferredRouter(prefix=prefix, tags=tags)``:

    * ``GET /users`` — the roster (``UserListResponse[row_model]``; its ``summary`` typed as
      ``summary_model`` and its query widened by ``roster_query_model``, where the app has
      them);
    * ``POST /users/{user_id}/active``, ``POST /users/{user_id}/role`` (or ``PUT …/roles``
      with ``role_sets``), ``POST`` and ``DELETE /users/{user_id}/password-change`` — each
      answers the account's row;
    * ``POST /users/{user_id}/mail`` → ``MailResult``;
    * ``PUT /users/{user_id}/reviewer`` → ``ReviewerResult``, with ``policy.review_locales``;
    * ``POST /users/{user_id}/erase`` → ``erasure_result_model``, where an operator erases
      (``deletion_mode`` ``operator``; where a job does, the route is not there);
    * ``GET /actions`` → ``AdminActionPage[action_row_model]``, ``GET /attention`` →
      ``attention_model``, ``GET /mail`` → ``MailBackendInfo``, ``POST /mail/test`` →
      ``MailTestResult``.

    Raises :class:`ValueError` for a policy naming a role the app does not have, for the
    global scope without a roster, for a ``summary_model`` without ``active_admins``, for a
    ``roster_query_model`` naming one of the kit's roster parameters and (0.36) for a
    ``row_model`` whose ``last_name_required`` disagrees with ``auth.last_name_required``."""
    auth = deps.auth
    deps.policy.check(auth.policy)
    _names_as_deps(deps.row_model, auth, "UserAdminDeps.row_model")
    Service = Annotated[UserAdminService[Any], Depends(_service(deps))]  # noqa: N806
    Admin = Annotated[Any, Depends(current_user(auth))]  # noqa: N806
    router = DeferredRouter(
        prefix=prefix,
        tags=list(tags),
        dependencies=[Depends(account_request_window(auth)), Depends(deps.guard or admin_guard(auth))],
    )
    row_model = deps.row_model
    list_model = _list_model(row_model, deps.summary_model)
    filters_of = _roster_filters(deps.roster_query_model)

    async def target(user_id: int, service: Service) -> Any:
        return await service.target(user_id)

    Target = Annotated[Any, Depends(target)]  # noqa: N806

    @router.get("/users", response_model=list_model)
    async def list_users(
        service: Service,
        admin: Admin,
        filters: Annotated[BaseModel | None, Depends(filters_of)],
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        sort: str | None = None,
        q: str | None = None,
        role: Annotated[list[str] | None, Query()] = None,
        state: Annotated[list[str] | None, Query()] = None,
    ) -> BaseModel:
        """One page of the people the admin administers (§3.1); ``422`` for a bad query."""
        found = await service.roster(
            admin, filters=filters, limit=limit, offset=offset, sort=sort, q=q, role=role, state=state
        )
        return list_model.model_validate(found)

    active_model = deps.active_change_model

    @router.post("/users/{user_id}/active", response_model=row_model)
    async def change_active(payload: active_model, admin: Admin, user: Target, service: Service) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """Deactivate (the address typed, every session ended) or reactivate (§4.1)."""
        body: ActiveChange = payload
        return await service.row(await service.set_active(admin, user, active=body.active, body=body))

    if deps.role_sets:
        roles_model = deps.roles_change_model

        @router.put("/users/{user_id}/roles", response_model=row_model)
        async def change_roles(payload: roles_model, admin: Admin, user: Target, service: Service) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
            """The account's roles in the scope (kastlan's company), acknowledged (§4.1)."""
            body: RolesChange = payload
            return await service.row(await service.change_roles(admin, user, frozenset(body.roles), body))
    else:
        role_model = deps.role_change_model

        @router.post("/users/{user_id}/role", response_model=row_model)
        async def change_role(payload: role_model, admin: Admin, user: Target, service: Service) -> BaseModel:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
            """The account's role, acknowledged (§4.1)."""
            body: RoleChange = payload
            return await service.row(await service.change_roles(admin, user, frozenset({body.role}), body))

    @router.post("/users/{user_id}/password-change", response_model=row_model)
    async def require_password_change(
        admin: Admin, user: Target, service: Service, payload: ActionConfirmation | None = None
    ) -> BaseModel:
        """A new password at the next sign-in, acknowledged; every session ends (§4.1). A body
        a proxy dropped is ``confirmation_required``: the action fails closed (§4.2)."""
        changed = await service.require_password_change(admin, user, payload or ActionConfirmation())
        return await service.row(changed)

    if auth.two_factor is not None:

        @router.post("/users/{user_id}/two-factor-reset", response_model=row_model)
        async def reset_two_factor(
            admin: Admin, user: Target, service: Service, payload: ActionConfirmation | None = None
        ) -> BaseModel:
            """Another account's second factor off, acknowledged, the account told (0.32)."""
            changed = await service.reset_two_factor(admin, user, payload or ActionConfirmation())
            return await service.row(changed)

    @router.delete("/users/{user_id}/password-change", response_model=row_model)
    async def withdraw_password_change(
        admin: Admin, user: Target, service: Service, payload: ActionConfirmation | None = None
    ) -> BaseModel:
        """Take the requirement back."""
        changed = await service.withdraw_password_change(admin, user, payload or ActionConfirmation())
        return await service.row(changed)

    mail_model = deps.mail_request_model

    @router.post("/users/{user_id}/mail", response_model=MailResult)
    async def send_mail(payload: mail_model, admin: Admin, user: Target, service: Service) -> MailResult:  # type: ignore[valid-type]  # ty: ignore[invalid-type-form]
        """The verification mail or a password reset again; the link only on the console."""
        body: MailRequest = payload
        return MailResult.model_validate(await service.send_mail(admin, user, body.kind, body))

    if deps.policy.review_locales:

        @router.put("/users/{user_id}/reviewer", response_model=ReviewerResult)
        async def set_reviewer(payload: ReviewerUpdate, admin: Admin, user: Target, service: Service) -> ReviewerResult:
            """The reviewer role and its scope in one write (§4.1)."""
            return await service.set_reviewer(admin, user, payload)

    if auth.policy.deletion_mode is DeletionMode.OPERATOR:
        erasure_model = deps.erasure_result_model

        @router.post("/users/{user_id}/erase", response_model=erasure_model)
        async def erase_account(
            admin: Admin, user: Target, service: Service, payload: ActionConfirmation | None = None
        ) -> BaseModel:
            """Erase an account that asked to be deleted, its address typed (§6.4)."""
            return erasure_model.model_validate(await service.erase(admin, user, payload or ActionConfirmation()))

    action_page = AdminActionPage[deps.action_row_model]  # type: ignore[name-defined]  # ty: ignore[invalid-type-form]

    @router.get("/actions", response_model=action_page)
    async def list_actions(
        service: Service,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        offset: Annotated[int, Query(ge=0)] = 0,
        target: Annotated[int | None, Query(description="Only the actions on this account")] = None,
        target_email: Annotated[
            str | None, Query(max_length=320, description="Only the actions on this address (an invitation's)")
        ] = None,
    ) -> BaseModel:
        """The admin log, newest first (§4.3); ``target_email`` (0.31) needs a log that pages by
        address, else ``501``."""
        try:
            page = await service.actions(limit=limit, offset=offset, target_user_id=target, target_email=target_email)
        except NotImplementedError as exc:
            raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, str(exc)) from exc
        return action_page.model_validate(page)

    attention_model = deps.attention_model

    @router.get("/attention", response_model=attention_model)
    async def attention(admin: Admin, service: Service) -> AdminAttention:
        """What waits on the admin: the overview's tiles and the menu's badge (admin §2.4)."""
        return await service.attention(admin, attention_model)

    @router.get("/mail", response_model=MailBackendInfo)
    async def mail_backend() -> MailBackendInfo:
        """The transport the mail actions go through, before any of them is sent."""
        return MailBackendInfo(mail_backend=auth.mail_backend)

    @router.post("/mail/test", response_model=MailTestResult)
    async def send_test_mail(admin: Admin, service: Service) -> MailTestResult:
        """One mail to the admin's own address, awaited, to see the transport work (admin §9.2)."""
        return await service.test_mail(admin)

    return router
