"""``user_admin_router`` in the global scope (keksdose, Kurvenschmiede, Staunlabor): the
roster, the four actions, the reviewer scope, the log, the overview, the mail routes and the
operator's erasure, over HTTP (user-admin §3–§6, admin §2.4, §9.2)."""

from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel

from eifi1_server_kit.auth import OneTimeTokenKind
from eifi1_server_kit.auth.ports import TwoFactorState
from eifi1_server_kit.auth.router import invitations_admin_router
from eifi1_server_kit.auth.service import AuthHooks, SessionsEndedReason
from eifi1_server_kit.user_admin import (
    AdminAction,
    AdminUserRow,
    ConfirmationLevel,
    ErasureResult,
    admin_action_record,
)
from eifi1_server_kit.user_admin.service import AdminPolicy, UserAdminHooks
from eifi1_server_kit.user_admin.testing import InMemoryRosterStore
from tests.auth._world import PASSWORD
from tests.auth_fakes import MemoryUser
from tests.user_admin._admin_world import AdminWorld

TYPED = {"confirm_email": "ada@example.com"}


def code(response: Any) -> str:
    found: str = response.json()["code"]
    return found


# ── the guard ───────────────────────────────────────────────────────────────


async def test_every_admin_route_refuses_a_member_and_a_caller_without_a_session(world: AdminWorld) -> None:
    member = await world.token_of(world.account(email="bob@example.com"))
    routers = (world.admin_router, invitations_admin_router(world.deps))
    routes = [route for router in routers for route in router.routes if isinstance(route, APIRoute)]
    assert len(routes) == 15
    for route in routes:
        path = route.path.replace("{user_id}", "1").replace("{invitation_id}", "1")
        for method in route.methods or ():
            refused = await world.call(method, path, token=member, json={})
            assert (refused.status_code, code(refused)) == (403, "admin_required"), (method, path)
            anonymous = await world.call(method, path, json={})
            assert (anonymous.status_code, code(anonymous)) == (401, "not_signed_in"), (method, path)


# ── the roster ──────────────────────────────────────────────────────────────


async def test_the_roster_pages_people_with_the_active_admins_and_the_levels(cutoff_world: AdminWorld) -> None:
    world = cutoff_world
    _, token = await world.admin_token()
    world.account(email="ada@example.com", last_name="Byron", device_timezone="Europe/Zurich")
    world.account(email="bob@example.com", last_name="Babbage", is_active=False)
    world.account(email="demo@example.com", is_demo=True)
    response = await world.call("GET", "/admin/users?sort=name&state=active", token=token)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert [row["email"] for row in answer["users"]] == ["ada@example.com", "root@example.com"]
    assert answer["total"] == 2 and answer["mail_backend"] == "resend"
    assert answer["summary"] == {"active_admins": 1}
    assert answer["levels"]["deactivate"] == "type_email" and answer["levels"]["role"] == "acknowledge"
    assert "erase" not in answer["levels"], "a job erases here: no admin action"
    assert "plan" not in answer["levels"], "the app's own actions are the app's levels"
    assert "device_timezone" not in answer["users"][0], "where a device was is never the roster's"
    assert answer["users"][0]["email_verified"] is False
    searched = (await world.call("GET", "/admin/users?q=babbage", token=token)).json()
    assert [row["email"] for row in searched["users"]] == ["bob@example.com"]
    refused = await world.call("GET", "/admin/users?state=invited", token=token)
    assert refused.status_code == 422, "an app's user rows are never invited ones"
    assert (await world.call("GET", "/admin/users?role=OWNER", token=token)).status_code == 422
    assert (await world.call("GET", "/admin/users?limit=500", token=token)).status_code == 422


async def test_an_app_draws_its_own_row() -> None:
    class Row(AdminUserRow):
        plan: str | None = None

    world = AdminWorld(admin={"row_model": Row})
    async with world.client:

        async def to_row(user: MemoryUser) -> BaseModel:
            return Row.model_validate(user, from_attributes=True).model_copy(update={"plan": "pro"})

        world.admin_hooks = UserAdminHooks(to_row=to_row)
        _, token = await world.admin_token()
        answer = (await world.call("GET", "/admin/users", token=token)).json()
        assert answer["users"][0]["plan"] == "pro"


async def test_where_one_name_is_enough_the_roster_says_so_too() -> None:
    """0.36: the roster's row says ``last_name_required`` as ``AuthDeps`` does, on the list and
    on the row the actions answer."""
    from eifi1_server_kit.auth import UserResponse
    from eifi1_server_kit.user_admin import AdminUserRowBase

    class Me(UserResponse):
        last_name_required = False

    class Row(AdminUserRowBase):
        last_name_required = False
        plan: str | None = None

    world = AdminWorld(last_name_required=False, me_model=Me, admin={"row_model": Row})
    async with world.client:
        _, token = await world.admin_token(first_name="Ada", last_name="")
        (row,) = (await world.call("GET", "/admin/users", token=token)).json()["users"]
        assert (row["last_name"], row["name_incomplete"]) == ("", False)
        member = world.account(first_name="Grace", last_name="")
        changed = await world.call(
            "POST", f"/admin/users/{member.id}/role", token=token, json={"role": "ADMIN", "acknowledged": True}
        )
        assert changed.status_code == 200 and changed.json()["name_incomplete"] is False


def test_a_row_that_disagrees_with_the_account_router_is_refused_when_built() -> None:
    from eifi1_server_kit.auth import UserResponse
    from eifi1_server_kit.user_admin import AdminUserRow

    class Me(UserResponse):
        last_name_required = False

    class OneNameRow(AdminUserRow):
        last_name_required = False

    with pytest.raises(ValueError, match=r"row_model OneNameRow.last_name_required False disagrees"):
        AdminWorld(admin={"row_model": OneNameRow})
    with pytest.raises(ValueError, match=r"row_model AdminUserRow.last_name_required True disagrees"):
        AdminWorld(last_name_required=False, me_model=Me)


async def test_an_app_s_row_on_the_base_answers_the_names_without_a_display_name() -> None:
    """keksdose's rule (auth §3.2): an answer about ANOTHER person carries first and last name
    and no formatted ``display_name``; a row on ``AdminUserRowBase`` leaves it out of the
    answer and the schema, and the kit's ``AdminUserRow`` still has it."""
    from eifi1_server_kit.user_admin import AdminUserRowBase

    class Row(AdminUserRowBase):
        plan: str | None = None

    world = AdminWorld(admin={"row_model": Row})
    async with world.client:
        _, token = await world.admin_token(first_name="Ada", last_name="")
        (row,) = (await world.call("GET", "/admin/users", token=token)).json()["users"]
        assert (row["first_name"], row["last_name"], row["name_incomplete"]) == ("Ada", "", True)
        assert "display_name" not in row and "email_verified" in row and "totp_enabled" in row
        schema = world.app.openapi()["components"]["schemas"]
        assert "display_name" not in schema["Row"]["properties"]
        assert "name_incomplete" in schema["Row"]["properties"]
        changed = await world.call(
            "POST",
            f"/admin/users/{world.account().id}/role",
            token=token,
            json={"role": "MEMBER", "acknowledged": True},
        )
        assert changed.status_code == 200 and "display_name" not in changed.json()

    plain = AdminWorld()
    async with plain.client:
        _, token = await plain.admin_token()
        (row,) = (await plain.call("GET", "/admin/users", token=token)).json()["users"]
        assert "display_name" in row
        assert "display_name" in plain.app.openapi()["components"]["schemas"]["AdminUserRow"]["properties"]


class KeksdoseSummary(BaseModel):
    """keksdose's install-wide counts (a few of them), the kit's ``active_admins`` among them."""

    active_admins: int
    total: int
    by_plan: dict[str, int]


async def test_the_app_adds_its_own_counts_to_the_roster_s_summary_and_types_them() -> None:
    """keksdose's roster summary: the app's install-wide counts beside the kit's, the kit's
    ``active_admins`` never overridden, and the OpenAPI types them with ``summary_model``."""
    world = AdminWorld(admin={"summary_model": KeksdoseSummary})
    async with world.client:
        asked: list[int] = []

        async def summary(admin: MemoryUser) -> dict[str, Any]:
            asked.append(admin.id)
            return {"total": 7, "by_plan": {"free": 5, "pro": 2}, "active_admins": 99}

        world.admin_hooks = UserAdminHooks(summary=summary)
        admin, token = await world.admin_token()
        answer = (await world.call("GET", "/admin/users?q=nobody", token=token)).json()
        assert answer["summary"] == {"active_admins": 1, "total": 7, "by_plan": {"free": 5, "pro": 2}}
        assert asked == [admin.id]
        schema = world.app.openapi()["components"]["schemas"]
        listed = next(name for name in schema if name.startswith("UserListResponse"))
        summary_field = schema[listed]["properties"]["summary"]
        assert {"$ref": "#/components/schemas/KeksdoseSummary"} in summary_field["anyOf"]

    plain = AdminWorld()
    async with plain.client:
        _, token = await plain.admin_token()
        assert (await plain.call("GET", "/admin/users", token=token)).json()["summary"] == {"active_admins": 1}


def test_a_summary_model_without_the_kit_s_active_admins_is_refused() -> None:
    class Counts(BaseModel):
        total: int

    with pytest.raises(ValueError, match="active_admins"):
        AdminWorld(admin={"summary_model": Counts})


class KeksdoseFilters(BaseModel):
    """keksdose's roster filters beside the kit's query."""

    plan: str | None = None
    privacy_mode: str | None = None
    created_from: date | None = None
    created_to: date | None = None


async def test_the_roster_takes_the_app_s_own_filters_and_hands_them_to_its_store() -> None:
    """keksdose's plan, privacy mode and dates: ``roster_query_model`` adds them to ``GET
    /admin/users`` alone, and the store's ``page`` gets them as ``filters``."""
    seen: list[Any] = []

    class FilteringRoster(InMemoryRosterStore):
        async def page(self, query: Any, *, admin_role: str, reviewer_role: str | None, filters: Any = None) -> Any:
            seen.append(filters)
            rows, _ = await super().page(query, admin_role=admin_role, reviewer_role=reviewer_role, filters=filters)
            kept = [row for row in rows if filters is None or filters.plan is None or row.first_name == filters.plan]
            return kept, len(kept)

    world = AdminWorld(admin={"roster_query_model": KeksdoseFilters})
    world.roster = FilteringRoster(world.users.rows)
    async with world.client:
        _, token = await world.admin_token(first_name="free")
        world.account(email="pro@example.com", first_name="pro")
        response = await world.call(
            "GET", "/admin/users?plan=pro&created_from=2026-11-01&sort=name&limit=10", token=token
        )
        assert response.status_code == 200, response.text
        assert [row["email"] for row in response.json()["users"]] == ["pro@example.com"]
        assert seen == [KeksdoseFilters(plan="pro", created_from=date(2026, 11, 1))]
        bad = await world.call("GET", "/admin/users?created_from=soon", token=token)
        assert bad.status_code == 422
        paths = world.app.openapi()["paths"]
        names = {param["name"] for param in paths["/api/v1/admin/users"]["get"]["parameters"]}
        assert {"limit", "q", "role", "state", "plan", "privacy_mode", "created_from", "created_to"} <= names
        attention = {param["name"] for param in paths["/api/v1/admin/attention"]["get"].get("parameters", [])}
        assert "plan" not in attention, "only the roster's own route takes the filters"


async def test_without_a_filter_model_a_store_without_filters_still_runs(world: AdminWorld) -> None:
    class OldRoster(InMemoryRosterStore):
        async def page(self, query: Any, *, admin_role: str, reviewer_role: str | None) -> Any:  # type: ignore[override]
            return await super().page(query, admin_role=admin_role, reviewer_role=reviewer_role)

    world.roster = OldRoster(world.users.rows)
    _, token = await world.admin_token()
    response = await world.call("GET", "/admin/users?plan=pro", token=token)
    assert response.status_code == 200 and response.json()["total"] == 1


def test_a_filter_model_naming_a_kit_parameter_is_refused() -> None:
    class Clash(BaseModel):
        q: str | None = None

    with pytest.raises(ValueError, match="'q'"):
        AdminWorld(admin={"roster_query_model": Clash})


# ── deactivate and reactivate ───────────────────────────────────────────────


async def test_deactivating_asks_for_the_address_ends_every_session_and_logs(cutoff_world: AdminWorld) -> None:
    world = cutoff_world
    admin, token = await world.admin_token()
    user = world.account()
    theirs = await world.token_of(user)
    await world.tokens.put(
        OneTimeTokenKind.EMAIL_CHANGE,
        user_id=user.id,
        token_hash="h",
        email="new@example.com",
        expires_at=world.clock(),
    )
    told: list[str] = []

    async def sessions_ended(account: MemoryUser, reason: SessionsEndedReason) -> None:
        told.append(reason)

    world.hooks = AuthHooks(sessions_ended=sessions_ended)
    path = f"/admin/users/{user.id}/active"
    missing = await world.call("POST", path, token=token, json={"active": False})
    assert (missing.status_code, code(missing)) == (409, "confirmation_required")
    wrong = await world.call("POST", path, token=token, json={"active": False, "confirm_email": "bob@example.com"})
    assert code(wrong) == "confirmation_mismatch"
    response = await world.call("POST", path, token=token, json={"active": False, "confirm_email": "ADA@example.com "})
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False and not user.is_active
    assert user.sessions_invalid_before == world.clock()  # type: ignore[attr-defined]
    assert await world.tokens.pending(OneTimeTokenKind.EMAIL_CHANGE, user.id) is None
    assert told == ["deactivated"]
    assert code(await world.call("GET", "/auth/me", token=theirs)) == "session_ended"
    (row,) = world.log.rows
    assert (row.action, row.actor_id, row.target_user_id, row.detail) == (
        "deactivate",
        admin.id,
        user.id,
        {"sessions_ended": True},
    )
    again = await world.call("POST", path, token=token, json={"active": False, **TYPED})
    assert again.status_code == 200 and len(world.log.rows) == 1, "no change, no row"


async def test_an_admin_never_deactivates_themselves(world: AdminWorld) -> None:
    admin, token = await world.admin_token()
    response = await world.call(
        "POST", f"/admin/users/{admin.id}/active", token=token, json={"active": False, "confirm_email": admin.email}
    )
    assert (response.status_code, code(response)) == (409, "self_action")


async def test_reactivating_withdraws_a_pending_deletion(world: AdminWorld) -> None:
    _admin, token = await world.admin_token()
    user = world.account(is_active=False, deletion_requested_at=world.clock(), deletion_scheduled_at=world.clock())
    plain = world.account(email="bob@example.com", is_active=False)
    withdrawn: list[int] = []

    async def on_deletion_withdrawn(account: MemoryUser) -> None:
        withdrawn.append(account.id)

    world.hooks = AuthHooks(on_deletion_withdrawn=on_deletion_withdrawn)
    response = await world.call("POST", f"/admin/users/{user.id}/active", token=token, json={"active": True})
    assert response.status_code == 200 and response.json()["deletion_requested_at"] is None
    assert user.is_active and user.deletion_scheduled_at is None and withdrawn == [user.id]
    assert world.log.actions() == ["deletion_cancel", "reactivate"]
    await world.call("POST", f"/admin/users/{plain.id}/active", token=token, json={"active": True})
    assert plain.is_active and world.log.actions()[-1] == "reactivate" and withdrawn == [user.id]


async def test_an_account_not_found_and_a_demo_account_are_refused(cutoff_world: AdminWorld) -> None:
    world = cutoff_world
    _, token = await world.admin_token()
    demo = world.account(email="demo@example.com", is_demo=True)
    missing = await world.call("POST", "/admin/users/999/active", token=token, json={"active": True})
    assert (missing.status_code, code(missing)) == (404, "user_not_found")
    refused = await world.call("POST", f"/admin/users/{demo.id}/active", token=token, json={"active": True})
    assert (refused.status_code, code(refused)) == (403, "demo_refused")


async def test_the_last_active_admin_stays_an_admin_whoever_asks() -> None:
    """An operator who holds no admin role (a custom guard) meets the rule the roster states."""

    async def operator_guard() -> None:
        return None

    world = AdminWorld(admin={"guard": operator_guard})
    async with world.client:
        operator = await world.token_of(world.account(email="op@example.com"))
        root = world.account(email="root@example.com", role="ADMIN")
        response = await world.call(
            "POST",
            f"/admin/users/{root.id}/active",
            token=operator,
            json={"active": False, "confirm_email": root.email},
        )
        assert (response.status_code, code(response)) == (409, "last_admin")
        demoted = await world.call(
            "POST", f"/admin/users/{root.id}/role", token=operator, json={"role": "MEMBER", "acknowledged": True}
        )
        assert code(demoted) == "last_admin"


# ── the role ────────────────────────────────────────────────────────────────


async def test_a_role_change_is_acknowledged_logged_and_takes_the_review_scope_with_it(world: AdminWorld) -> None:
    _admin, token = await world.admin_token()
    user = world.account(role="REVIEWER", translation_review_locales=["fr"], translation_review_areas=["auth"])
    path = f"/admin/users/{user.id}/role"
    missing = await world.call("POST", path, token=token, json={"role": "ADMIN"})
    assert code(missing) == "confirmation_required"
    response = await world.call("POST", path, token=token, json={"role": "ADMIN", "acknowledged": True})
    assert response.status_code == 200 and response.json()["role"] == "ADMIN"
    assert user.translation_review_locales is None and user.translation_review_areas is None
    (row,) = world.log.rows
    assert (row.action, row.detail) == ("role", {"from": "REVIEWER", "to": "ADMIN"})
    same = await world.call("POST", path, token=token, json={"role": "ADMIN"})
    assert same.status_code == 200 and len(world.log.rows) == 1, "no change: nothing to confirm, no row"


async def test_the_reviewer_role_comes_only_with_its_scope(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    user = world.account()
    response = await world.call(
        "POST", f"/admin/users/{user.id}/role", token=token, json={"role": "REVIEWER", "acknowledged": True}
    )
    assert (response.status_code, code(response)) == (422, "role_not_grantable")


async def test_an_admin_never_takes_their_own_admin_role_away(world: AdminWorld) -> None:
    admin, token = await world.admin_token()
    world.account(email="second@example.com", role="ADMIN")
    response = await world.call(
        "POST", f"/admin/users/{admin.id}/role", token=token, json={"role": "MEMBER", "acknowledged": True}
    )
    assert (response.status_code, code(response)) == (409, "self_action")


async def test_the_app_refuses_a_role_change_or_a_reactivation_through_its_hooks(world: AdminWorld) -> None:
    """kastlan's seats: a staff role, or switching a staff member on again, costs a seat."""
    from eifi1_server_kit.user_admin import AccountError, AccountErrorCode

    _, token = await world.admin_token()
    user = world.account(is_active=False)
    seen: list[tuple[frozenset[str], frozenset[str]]] = []

    async def role_changing(admin: MemoryUser, target: MemoryUser, before: Any, after: Any) -> None:
        seen.append((before, after))
        raise AccountError(AccountErrorCode.OTHER_COMPANIES)

    async def activating(admin: MemoryUser, target: MemoryUser) -> None:
        raise AccountError(AccountErrorCode.OTHER_COMPANIES)

    world.admin_hooks = UserAdminHooks(role_changing=role_changing, activating=activating)
    refused = await world.call(
        "POST", f"/admin/users/{user.id}/role", token=token, json={"role": "ADMIN", "acknowledged": True}
    )
    assert code(refused) == "other_companies" and user.role == "MEMBER"
    assert seen == [(frozenset({"MEMBER"}), frozenset({"ADMIN"}))]
    refused = await world.call("POST", f"/admin/users/{user.id}/active", token=token, json={"active": True})
    assert code(refused) == "other_companies" and not user.is_active


# ── the forced password change ──────────────────────────────────────────────


async def test_a_forced_password_change_ends_every_session_and_is_withdrawn(world: AdminWorld) -> None:
    _admin, token = await world.admin_token()
    user = world.account()
    theirs = await world.token_of(user)
    told: list[str] = []

    async def sessions_ended(account: MemoryUser, reason: SessionsEndedReason) -> None:
        told.append(reason)

    world.hooks = AuthHooks(sessions_ended=sessions_ended)
    path = f"/admin/users/{user.id}/password-change"
    dropped = await world.call("POST", path, token=token)
    assert (dropped.status_code, code(dropped)) == (409, "confirmation_required"), "a body a proxy dropped fails closed"
    response = await world.call("POST", path, token=token, json={"acknowledged": True})
    assert response.status_code == 200 and response.json()["password_change_required_at"] is not None
    assert told == ["password_change_required"]
    assert code(await world.call("GET", "/auth/me", token=theirs)) == "session_ended"
    challenge = await world.call("POST", "/auth/login", json={"email": user.email, "password": PASSWORD})
    assert "challenge_token" in challenge.json()
    await world.call("POST", path, token=token, json={"acknowledged": True})
    assert world.log.actions() == ["password_change_require"], "no change, no row"
    assert world.log.rows[0].detail == {"sessions_ended": True}
    withdrawn = await world.call("DELETE", path, token=token)
    assert withdrawn.status_code == 200 and withdrawn.json()["password_change_required_at"] is None
    await world.call("DELETE", path, token=token)
    assert world.log.actions() == ["password_change_require", "password_change_withdraw"]


async def test_a_deactivated_account_is_refused_a_forced_password_change(world: AdminWorld) -> None:
    """keksdose (0.32): the admin's mails' refusal, ``account_inactive``; nothing changed or
    logged, no session ended."""
    _, token = await world.admin_token()
    user = world.account(is_active=False)
    ended: list[str] = []

    async def sessions_ended(account: MemoryUser, reason: SessionsEndedReason) -> None:
        ended.append(reason)

    world.hooks = AuthHooks(sessions_ended=sessions_ended)
    response = await world.call(
        "POST", f"/admin/users/{user.id}/password-change", token=token, json={"acknowledged": True}
    )
    assert (response.status_code, code(response)) == (409, "account_inactive")
    assert user.password_change_required_at is None and world.log.rows == [] and ended == []


async def test_an_app_raises_a_level_for_an_account(world: AdminWorld) -> None:
    """keksdose: a password that opens a key makes the forced change ``type_email``."""
    _, token = await world.admin_token()
    user = world.account()

    async def confirmation(target: MemoryUser, action: AdminAction) -> ConfirmationLevel | None:
        return ConfirmationLevel.TYPE_EMAIL if action is AdminAction.PASSWORD_CHANGE_REQUIRE else None

    world.admin_hooks = UserAdminHooks(confirmation=confirmation)
    path = f"/admin/users/{user.id}/password-change"
    assert code(await world.call("POST", path, token=token, json={"acknowledged": True})) == "confirmation_required"
    assert (await world.call("POST", path, token=token, json=TYPED)).status_code == 200


# ── the mails ───────────────────────────────────────────────────────────────


async def test_an_admin_re_sends_the_verification_mail_and_is_told_whether_it_went(world: AdminWorld) -> None:
    admin, token = await world.admin_token()
    user = world.account()
    response = await world.call("POST", f"/admin/users/{user.id}/mail", token=token, json={"kind": "verification"})
    assert response.status_code == 200, response.text
    assert response.json() == {"sent": True, "mail_backend": "resend", "link": None}
    (mail,) = world.mailer.of("verification")
    assert mail.to == user.email
    (row,) = world.log.rows
    assert (row.action, row.actor_id, row.target_user_id, row.detail) == (
        "mail_verification",
        admin.id,
        user.id,
        {"sent": True},
    )


async def test_on_the_console_the_admin_is_shown_the_reset_link_once(operator_world: AdminWorld) -> None:
    world = operator_world
    _, token = await world.admin_token()
    user = world.account()
    response = await world.call("POST", f"/admin/users/{user.id}/mail", token=token, json={"kind": "password_reset"})
    answer = response.json()
    assert answer["mail_backend"] == "console" and answer["link"] == world.mailer.link("password_reset")
    assert world.log.actions() == ["mail_reset"]


async def test_no_mail_for_a_deactivated_account_or_a_verified_address(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    asleep = world.account(email="z@example.com", is_active=False)
    verified = world.account(email_verified_at=world.clock())
    refused = await world.call("POST", f"/admin/users/{asleep.id}/mail", token=token, json={"kind": "password_reset"})
    assert (refused.status_code, code(refused)) == (409, "account_inactive")
    refused = await world.call("POST", f"/admin/users/{verified.id}/mail", token=token, json={"kind": "verification"})
    assert (refused.status_code, code(refused)) == (409, "email_already_verified")
    sent = await world.call("POST", f"/admin/users/{verified.id}/mail", token=token, json={"kind": "password_reset"})
    assert sent.status_code == 200 and world.mailer.of("verification") == []


async def test_the_admin_s_mails_share_the_recipient_s_window(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    user = world.account()
    for _ in range(3):
        await world.call("POST", f"/admin/users/{user.id}/mail", token=token, json={"kind": "password_reset"})
    throttled = await world.call("POST", f"/admin/users/{user.id}/mail", token=token, json={"kind": "password_reset"})
    assert throttled.status_code == 429 and "Retry-After" in throttled.headers


async def test_the_transport_is_read_before_any_mail(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    assert (await world.call("GET", "/admin/mail", token=token)).json() == {"mail_backend": "resend"}


async def test_a_test_mail_goes_to_the_admin_alone_three_times_in_ten_minutes(world: AdminWorld) -> None:
    admin, token = await world.admin_token(locale="de-CH")
    for _ in range(3):
        response = await world.call("POST", "/admin/mail/test", token=token)
        assert response.json() == {"sent": True, "mail_backend": "resend"}
    assert {mail.to for mail in world.mailer.of("mail_test")} == {admin.email}
    assert "Testmail" in world.mailer.of("mail_test")[0].message.subject
    assert world.log.rows == [], "nobody is acted on"
    assert (await world.call("POST", "/admin/mail/test", token=token)).status_code == 429


async def test_a_demo_admin_sends_no_test_mail(cutoff_world: AdminWorld) -> None:
    world = cutoff_world
    _, token = await world.admin_token(is_demo=True)
    refused = await world.call("POST", "/admin/mail/test", token=token)
    assert (refused.status_code, code(refused)) == (403, "demo_refused")


# ── the reviewer scope ──────────────────────────────────────────────────────


async def test_the_reviewer_scope_sets_the_role_with_its_locales_and_takes_it_away(world: AdminWorld) -> None:
    _admin, token = await world.admin_token()
    user = world.account()
    path = f"/admin/users/{user.id}/reviewer"
    response = await world.call("PUT", path, token=token, json={"locales": ["FR", "de-ch"], "areas": ["feedback"]})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "user_id": user.id,
        "role": "REVIEWER",
        "locales": ["de-CH", "fr"],
        "areas": ["feedback"],
    }
    assert (user.role, user.translation_review_locales) == ("REVIEWER", ["de-CH", "fr"])
    (row,) = world.log.rows
    assert (row.action, row.detail) == (
        "reviewer",
        {"from": {"locales": [], "areas": None}, "to": {"locales": ["de-CH", "fr"], "areas": ["feedback"]}},
    ), "the scope before and after (0.32)"
    await world.call("PUT", path, token=token, json={"locales": ["fr", "de-CH"], "areas": ["feedback"]})
    assert len(world.log.rows) == 1, "no change, no row"
    moved = await world.call("PUT", path, token=token, json={"locales": ["it"]})
    assert moved.json()["role"] == "REVIEWER" and moved.json()["areas"] is None and len(world.log.rows) == 2
    assert world.log.rows[1].detail == {
        "from": {"locales": ["de-CH", "fr"], "areas": ["feedback"]},
        "to": {"locales": ["it"], "areas": None},
    }
    gone = await world.call("PUT", path, token=token, json={"locales": [], "areas": ["auth"]})
    assert gone.json() == {"user_id": user.id, "role": "MEMBER", "locales": [], "areas": None}
    assert (user.translation_review_locales, user.translation_review_areas) == (None, None)
    assert world.log.rows[2].detail == {
        "from": {"locales": ["it"], "areas": None},
        "to": {"locales": [], "areas": None},
    }


async def test_a_member_given_no_locales_stays_a_member_and_nothing_is_logged(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    user = world.account()
    answer = await world.call("PUT", f"/admin/users/{user.id}/reviewer", token=token, json={"locales": []})
    assert answer.json()["role"] == "MEMBER" and world.log.rows == []


async def test_an_admin_is_no_reviewer_and_an_unknown_locale_is_refused(world: AdminWorld) -> None:
    admin, token = await world.admin_token()
    refused = await world.call("PUT", f"/admin/users/{admin.id}/reviewer", token=token, json={"locales": ["fr"]})
    assert (refused.status_code, code(refused)) == (409, "reviewer_is_admin")
    user = world.account()
    unknown = await world.call("PUT", f"/admin/users/{user.id}/reviewer", token=token, json={"locales": ["xx"]})
    assert unknown.status_code == 422


async def test_without_review_locales_there_is_no_reviewer_route() -> None:
    world = AdminWorld(admin={"policy": AdminPolicy()})
    async with world.client:
        _, token = await world.admin_token()
        user = world.account()
        missing = await world.call("PUT", f"/admin/users/{user.id}/reviewer", token=token, json={"locales": []})
        assert missing.status_code == 404


async def test_a_reviewer_without_a_role_is_its_locales_alone() -> None:
    """kastlan's platform: no REVIEWER role, the scope's columns only."""
    world = AdminWorld(admin={"policy": replace(_review(), reviewer_role=None, roles=("ADMIN", "MEMBER"))})
    async with world.client:
        _, token = await world.admin_token()
        user = world.account()
        answer = await world.call("PUT", f"/admin/users/{user.id}/reviewer", token=token, json={"locales": ["it"]})
        assert answer.json()["role"] == "MEMBER" and user.translation_review_locales == ["it"]
        listed = (await world.call("GET", "/admin/users?state=reviewer", token=token)).json()
        assert [row["id"] for row in listed["users"]] == [user.id]


def _review() -> AdminPolicy:
    from tests.user_admin._admin_world import REVIEW

    return REVIEW


# ── the log ─────────────────────────────────────────────────────────────────


async def test_the_log_pages_newest_first_naming_the_people_and_the_groups(world: AdminWorld) -> None:
    admin, token = await world.admin_token()
    user = world.account()
    for minutes, action in ((1, "deactivate"), (2, "reactivate")):
        await world.log.add(
            admin_action_record(
                action,
                actor_id=admin.id,
                target_user_id=user.id,
                target_email=user.email,
                now=world.clock() + timedelta(minutes=minutes),
            )
        )
    gone = await world.log.add(
        admin_action_record("erase", actor_id=None, target_user_id=None, target_email=None, now=world.clock())
    )
    gone.target_group_id = 7

    async def group_names(ids: Any) -> dict[int, str | None]:
        return {7: "Fahrwerk"}

    world.admin_hooks = UserAdminHooks(group_names=group_names)
    answer = (await world.call("GET", "/admin/actions?limit=2", token=token)).json()
    assert answer["total"] == 3
    assert [row["action"] for row in answer["actions"]] == ["erase", "reactivate"]
    assert answer["actions"][0]["actor"] is None and answer["actions"][0]["target"] is None
    assert answer["actions"][0]["target_group"] == {"id": 7, "name": "Fahrwerk"}
    assert answer["actions"][1]["actor"]["email"] == admin.email
    assert answer["actions"][1]["target"] == {
        "id": user.id,
        "email": user.email,
        "first_name": "Ada",
        "last_name": "Lovelace",
    }
    mine = (await world.call("GET", f"/admin/actions?target={user.id}&offset=1", token=token)).json()
    assert mine["total"] == 2 and [row["action"] for row in mine["actions"]] == ["deactivate"]
    assert (await world.call("GET", "/admin/actions?limit=0", token=token)).status_code == 422


class _LogWithoutSearch:
    """An app's own admin log from before 0.31: no ``page_by_email``."""

    def __init__(self, log: Any) -> None:
        self._log = log

    async def add(self, record: Any) -> Any:
        return await self._log.add(record)

    async def page(self, *, target_user_id: int | None, limit: int, offset: int) -> Any:
        return await self._log.page(target_user_id=target_user_id, limit=limit, offset=offset)

    async def scrub_email(self, email: str) -> None:
        await self._log.scrub_email(email)


async def test_the_log_finds_the_rows_on_an_address(world: AdminWorld) -> None:
    """Kurvenschmiede's G9: an invitation's rows name an address and no account."""
    admin, token = await world.admin_token()
    user = world.account()
    for action, target_id, email in (
        ("deactivate", user.id, user.email),
        ("invite", None, "new@example.org"),
        ("invite_revoke", None, "new@example.org"),
    ):
        await world.log.add(
            admin_action_record(
                action, actor_id=admin.id, target_user_id=target_id, target_email=email, now=world.clock()
            )
        )
    found = (await world.call("GET", "/admin/actions?target_email=%20New@Example.org%20", token=token)).json()
    assert found["total"] == 2 and {row["action"] for row in found["actions"]} == {"invite", "invite_revoke"}
    both = await world.call("GET", f"/admin/actions?target={user.id}&target_email=new@example.org", token=token)
    assert both.json()["total"] == 0
    world.log = _LogWithoutSearch(world.log)  # type: ignore[assignment]
    refused = await world.call("GET", "/admin/actions?target_email=new@example.org", token=token)
    assert refused.status_code == 501
    assert (await world.call("GET", "/admin/actions", token=token)).json()["total"] == 3


# ── the overview ────────────────────────────────────────────────────────────


async def test_the_overview_counts_people_and_invitations_and_the_app_adds_its_own(cutoff_world: AdminWorld) -> None:
    world = cutoff_world
    _admin, token = await world.admin_token(created_at=world.clock() - timedelta(days=30))
    world.account(email="new@example.com")
    world.account(email="asked@example.com", is_active=False, deletion_requested_at=world.clock())
    world.account(email="demo@example.com", is_demo=True)
    world.invitations.seed(email="open@example.com")
    world.invitations.seed(email="old@example.com", expires_at=world.clock())
    world.invitations.seed(email="gone@example.com", revoked_at=world.clock())

    async def attention(viewer: MemoryUser) -> dict[str, Any]:
        return {"feedback_waiting": 4, "extra": {"support_waiting": 2}}

    world.admin_hooks = UserAdminHooks(attention=attention)
    answer = (await world.call("GET", "/admin/attention", token=token)).json()
    assert answer == {
        "feedback_waiting": 4,
        "deletion_requests": None,
        "invitations_pending": 1,
        "users_total": 3,
        "users_new_7d": 2,
        "extra": {"support_waiting": 2},
    }


async def test_an_operator_counts_the_deletion_requests_and_a_demo_admin_sees_no_count(
    operator_world: AdminWorld,
) -> None:
    world = operator_world
    _, token = await world.admin_token()
    world.account(email="asked@example.com", is_active=False, deletion_requested_at=world.clock())
    assert (await world.call("GET", "/admin/attention", token=token)).json()["deletion_requests"] == 1
    demo_world = AdminWorld(cutoff=True)
    async with demo_world.client:

        async def attention(viewer: MemoryUser) -> dict[str, Any]:
            return {"extra": {"awaiting_verdict": 3}}

        demo_world.admin_hooks = UserAdminHooks(attention=attention)
        _, demo = await demo_world.admin_token(is_demo=True)
        answer = (await demo_world.call("GET", "/admin/attention", token=demo)).json()
        assert answer["users_total"] is None and answer["extra"] == {"awaiting_verdict": None}


# ── the operator's erasure ──────────────────────────────────────────────────


async def test_an_operator_erases_an_account_that_asked(operator_world: AdminWorld) -> None:
    class Erased(ErasureResult):
        handed_over: int = 0
        by_admin: int = 0

    world = AdminWorld(policy=operator_world.deps.policy, admin={"erasure_result_model": Erased})
    async with world.client:
        admin, token = await world.admin_token()
        user = world.account(is_active=False, deletion_requested_at=world.clock())
        purged: list[Any] = []

        async def erase(account: MemoryUser, *, actor_id: int | None) -> dict[str, Any]:
            return {"handed_over": 2, "by_admin": int(actor_id == admin.id)}

        async def purge_files(keys: Any) -> None:
            purged.append(list(keys))

        async def erase_author(user_id: int, identifiers: Any) -> Any:
            return SimpleNamespace(reports=1, keys=("feedback/x.png",))

        world.hooks = AuthHooks(erase=erase, purge_files=purge_files)
        world.feedback = SimpleNamespace(erase_author=erase_author)
        path = f"/admin/users/{user.id}/erase"
        assert code(await world.call("POST", path, token=token)) == "confirmation_required"
        response = await world.call("POST", path, token=token, json=TYPED)
        assert response.status_code == 200, response.text
        assert response.json() == {"feedback_anonymised": 1, "handed_over": 2, "by_admin": 1}
        assert await world.users.get(user.id) is None and purged == [["feedback/x.png"]]
        levels = (await world.call("GET", "/admin/users", token=token)).json()["levels"]
        assert levels["erase"] == "type_email"
        erased = world.log.rows[-1]
        assert (erased.action, erased.actor_id, erased.target_user_id) == ("erase", admin.id, None)


async def test_only_an_account_that_asked_is_erased(operator_world: AdminWorld) -> None:
    world = operator_world
    admin, token = await world.admin_token()
    active = world.account(email="ada@example.com")
    asleep = world.account(email="bob@example.com", is_active=False)
    for user in (active, asleep):
        refused = await world.call(
            "POST", f"/admin/users/{user.id}/erase", token=token, json={"confirm_email": user.email}
        )
        assert (refused.status_code, code(refused)) == (409, "deletion_not_requested")
    mine = await world.call("POST", f"/admin/users/{admin.id}/erase", token=token, json={"confirm_email": admin.email})
    assert code(mine) == "self_action"
    assert world.users.rows.keys() >= {active.id, asleep.id}


async def test_where_a_job_erases_there_is_no_erase_route(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    user = world.account(is_active=False, deletion_requested_at=world.clock())
    assert (await world.call("POST", f"/admin/users/{user.id}/erase", token=token, json=TYPED)).status_code == 404


# ── building it ─────────────────────────────────────────────────────────────


def test_the_global_scope_needs_a_roster(world: AdminWorld) -> None:
    from eifi1_server_kit.user_admin.router import UserAdminDeps, user_admin_router

    with pytest.raises(ValueError, match="roster"):
        user_admin_router(UserAdminDeps(auth=world.deps))


@pytest.mark.parametrize(
    ("policy", "message"),
    [
        (AdminPolicy(roles=("MEMBER", "REVIEWER")), "ADMIN"),
        (AdminPolicy(roles=("ADMIN", "MEMBER"), reviewer_role="REVIEWER"), "REVIEWER"),
        (AdminPolicy(grantable=("ADMIN", "OWNER")), "OWNER"),
    ],
)
def test_a_policy_that_names_a_role_the_app_has_not_is_refused(
    world: AdminWorld, policy: AdminPolicy, message: str
) -> None:
    from eifi1_server_kit.user_admin.router import UserAdminDeps, user_admin_router

    with pytest.raises(ValueError, match=message):
        user_admin_router(UserAdminDeps(auth=world.deps, roster=lambda: world.roster, policy=policy))


# ── the roles an admin gives are the roles an invitation names (0.30) ──────


async def test_invitable_roles_do_not_limit_what_the_role_change_gives() -> None:
    """Staunlabor and Kurvenschmiede (G8): invite as a member, promote to admin later."""
    world = AdminWorld(policy=replace(_auth_policy(), invitable_roles=("MEMBER", "REVIEWER")))
    async with world.client:
        _, token = await world.admin_token()
        user = world.account()
        promoted = await world.call(
            "POST", f"/admin/users/{user.id}/role", token=token, json={"role": "ADMIN", "acknowledged": True}
        )
        assert promoted.status_code == 200, promoted.text
    narrow = AdminWorld(admin={"policy": AdminPolicy(grantable=("MEMBER",))})
    async with narrow.client:
        _, token = await narrow.admin_token()
        user = narrow.account()
        refused = await narrow.call(
            "POST", f"/admin/users/{user.id}/role", token=token, json={"role": "ADMIN", "acknowledged": True}
        )
        assert (refused.status_code, code(refused)) == (422, "role_not_grantable")


def test_an_invitable_role_must_be_grantable_or_the_reviewer_role() -> None:
    from eifi1_server_kit.user_admin.router import UserAdminDeps, user_admin_router
    from tests.auth._world import World

    def build(invitable: tuple[str, ...], grantable: tuple[str, ...] | None = None) -> None:
        auth = World(policy=replace(_auth_policy(), invitable_roles=invitable)).deps
        user_admin_router(UserAdminDeps(auth=auth, roster=lambda: None, policy=AdminPolicy(grantable=grantable)))

    build(("MEMBER",), ("ADMIN", "MEMBER"))  # a subset: invite members, promote admins
    build(("MEMBER", "REVIEWER"))  # the reviewer role is invitable, though only /reviewer gives it
    with pytest.raises(ValueError, match="invitable_roles"):
        build(("MEMBER", "ADMIN"), ("MEMBER",))  # an invitation would give what an admin cannot
    with pytest.raises(ValueError, match="OWNER"):
        build(("MEMBER", "OWNER"))


def _auth_policy() -> Any:
    from tests.auth._world import POLICY

    return POLICY


async def test_the_roster_answers_the_levels_of_the_app_s_own_actions_too() -> None:
    """Kurvenschmiede's page asks for its transfer and plan change from the roster's levels."""
    from eifi1_server_kit.user_admin import AdminAction

    world = AdminWorld(admin={"policy": AdminPolicy(app_actions=(AdminAction.TRANSFER, AdminAction.PLAN))})
    async with world.client:
        _, token = await world.admin_token()
        levels = (await world.call("GET", "/admin/users", token=token)).json()["levels"]
        assert (levels["transfer"], levels["plan"], levels["role"]) == ("type_email", "acknowledge", "acknowledge")


async def test_without_hooks_or_feedback_the_router_runs_on_its_defaults(operator_world: AdminWorld) -> None:
    from eifi1_server_kit.user_admin.router import UserAdminDeps

    defaults = {name: UserAdminDeps.__dataclass_fields__[name].default for name in ("hooks", "feedback")}
    world = AdminWorld(policy=operator_world.deps.policy, admin=defaults)
    async with world.client:
        _, token = await world.admin_token()
        user = world.account(is_active=False, deletion_requested_at=world.clock())
        assert (await world.call("GET", "/admin/attention", token=token)).json()["deletion_requests"] == 1
        erased = await world.call("POST", f"/admin/users/{user.id}/erase", token=token, json=TYPED)
        assert erased.json() == {"feedback_anonymised": 0}


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib
    import sys

    monkeypatch.delitem(sys.modules, "eifi1_server_kit.user_admin.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.user_admin.router")


async def test_the_admin_routes_share_the_account_routes_window(world: AdminWorld) -> None:
    from eifi1_server_kit.auth import AuthLimiters, Budget

    _, token = await world.admin_token()
    world.app.state.auth_limiters = AuthLimiters(requests=Budget(1, 60))
    assert (await world.call("GET", "/admin/users", token=token)).status_code == 200
    assert (await world.call("GET", "/admin/actions", token=token)).status_code == 429


async def test_the_roster_asks_the_app_for_its_rows_in_one_batch(world: AdminWorld) -> None:
    """Kurvenschmiede's G13 (0.32): ``to_rows`` answers a page's rows at once, so the app's
    own columns (its subscriptions) are one query, not one per row; a single action's row is
    a batch of one."""
    batches: list[int] = []

    async def to_rows(users: Any) -> list[AdminUserRow]:
        batches.append(len(users))
        return [
            AdminUserRow.model_validate(user, from_attributes=True).model_copy(
                update={"email_verified": user.email_verified_at is not None}
            )
            for user in users
        ]

    world.admin_hooks = UserAdminHooks(to_rows=to_rows)
    _, token = await world.admin_token()
    people = [world.account(email=f"p{n}@example.org") for n in range(3)]
    listed = (await world.call("GET", "/admin/users?limit=50", token=token)).json()
    assert batches == [len(listed["users"])] and len(listed["users"]) >= 3
    await world.call("POST", f"/admin/users/{people[0].id}/password-change", token=token, json={"acknowledged": True})
    assert batches[-1] == 1


async def test_a_batch_that_answers_another_number_of_rows_is_refused(world: AdminWorld) -> None:
    async def to_rows(users: Any) -> list[AdminUserRow]:
        return []

    world.admin_hooks = UserAdminHooks(to_rows=to_rows)
    _, token = await world.admin_token()
    with pytest.raises(ValueError, match="to_rows"):
        await world.call("GET", "/admin/users", token=token)


async def test_the_hooks_add_their_counts_to_the_rows_of_the_session_ends(world: AdminWorld) -> None:
    """keksdose's KG-7 (0.32): what ``sessions_ended`` and ``activating`` answer joins the
    deactivate, password-change and reactivate rows' detail (its API-token counts)."""
    from eifi1_server_kit.user_admin.service import UserAdminHooks

    _, token = await world.admin_token()
    user = world.account(email="ada@example.com")

    async def sessions_ended(account: MemoryUser, reason: SessionsEndedReason) -> dict[str, int]:
        return {"revoked_api_token_count": 2} if reason == "deactivated" else {"live_api_token_count": 1}

    async def activating(admin: MemoryUser, target: MemoryUser) -> dict[str, int]:
        return {"resumed_subscriptions": 1}

    world.hooks = AuthHooks(sessions_ended=sessions_ended)
    world.admin_hooks = UserAdminHooks(activating=activating)
    path = f"/admin/users/{user.id}/active"
    await world.call("POST", path, token=token, json={"active": False, "confirm_email": "ada@example.com"})
    await world.call("POST", path, token=token, json={"active": True, "acknowledged": True})
    await world.call("POST", f"/admin/users/{user.id}/password-change", token=token, json={"acknowledged": True})
    assert [(row.action, dict(row.detail)) for row in world.log.rows] == [
        ("deactivate", {"sessions_ended": True, "revoked_api_token_count": 2}),
        ("reactivate", {"resumed_subscriptions": 1}),
        ("password_change_require", {"sessions_ended": True, "live_api_token_count": 1}),
    ]


# --- the second factor's reset (0.32, Marcel 2026-11-14) ------------------------------------------


async def test_an_admin_switches_off_another_account_s_second_factor_and_it_is_told() -> None:
    world = AdminWorld(two_factor=True)
    async with world.client:
        admin, token = await world.admin_token()
        user = world.account()
        world.two_factor_store.states[user.id] = TwoFactorState(
            enabled=True, secret="enc:v1:x", last_step=1, backup_codes=("digest",)
        )
        rows = (await world.call("GET", "/admin/users", token=token)).json()["users"]
        assert {row["id"]: row["totp_enabled"] for row in rows} == {admin.id: False, user.id: True}
        path = f"/admin/users/{user.id}/two-factor-reset"
        dropped = await world.call("POST", path, token=token)
        assert (dropped.status_code, code(dropped)) == (409, "confirmation_required")
        before = world.after.commits
        response = await world.call("POST", path, token=token, json={"acknowledged": True})
        assert response.status_code == 200 and response.json()["totp_enabled"] is False
        assert world.two_factor_store.states[user.id] == TwoFactorState()
        assert world.log.actions() == ["two_factor_reset"]
        (mail,) = world.mailer.of("two_factor_reset_notice")
        assert mail.to == user.email and mail.after_commits > before, "told after the commit"
        # Off already: nothing changes, no row, no mail.
        await world.call("POST", path, token=token, json={"acknowledged": True})
        assert world.log.actions() == ["two_factor_reset"] and len(world.mailer.of("two_factor_reset_notice")) == 1
        # Never one's own: settings or a backup code.
        world.two_factor_store.states[admin.id] = TwoFactorState(enabled=True, secret="enc:v1:y")
        own = await world.call(
            "POST", f"/admin/users/{admin.id}/two-factor-reset", token=token, json={"acknowledged": True}
        )
        assert (own.status_code, code(own)) == (409, "self_action")
        assert (await world.call("GET", "/admin/users", token=token)).json()["levels"][
            "two_factor_reset"
        ] == "acknowledge"


async def test_an_admin_s_reset_drops_a_setup_left_pending_while_two_factor_is_off() -> None:
    """keksdose (0.37): a pending secret this server cannot open stops the rotation at its row,
    and only its owner could replace it — the admin's reset clears it. Still "off already": no
    confirmation asked, no row, no mail, and the row answers ``totp_enabled: false``."""
    world = AdminWorld(two_factor=True)
    async with world.client:
        _, token = await world.admin_token()
        user = world.account()
        world.two_factor_store.states[user.id] = TwoFactorState(pending_secret="enc:v1:no-key-opens-this")
        response = await world.call("POST", f"/admin/users/{user.id}/two-factor-reset", token=token)
        assert response.status_code == 200 and response.json()["totp_enabled"] is False
        assert world.two_factor_store.states[user.id] == TwoFactorState()
        assert world.log.actions() == [] and world.mailer.of("two_factor_reset_notice") == []


async def test_a_factor_switched_on_after_the_admin_s_check_goes_only_with_the_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The race the off branch must not open: 2FA off at the route's check, then its owner
    confirms the setup before the reset takes the row's lock. Unconfirmed, the reset is
    ``pending_only``: the live factor stays, nothing is logged, nobody is told, and the row
    answers what is there."""
    world = AdminWorld(two_factor=True)
    async with world.client:
        _, token = await world.admin_token()
        user = world.account()
        store = world.two_factor_store
        store.states[user.id] = TwoFactorState(pending_secret="enc:v1:p")
        live = TwoFactorState(enabled=True, secret="enc:v1:p", last_step=3, backup_codes=("d",))
        read = store.state

        async def switched_on_before_the_lock(user_id: int, *, lock: bool = False) -> TwoFactorState:
            if lock:
                store.states[user_id] = live
            return await read(user_id, lock=lock)

        monkeypatch.setattr(store, "state", switched_on_before_the_lock)
        response = await world.call("POST", f"/admin/users/{user.id}/two-factor-reset", token=token)
        assert response.status_code == 200 and response.json()["totp_enabled"] is True
        assert store.states[user.id] == live and store.locked == [user.id]
        assert world.log.actions() == [] and world.mailer.of("two_factor_reset_notice") == []


async def test_without_the_second_factor_there_is_no_reset_route(world: AdminWorld) -> None:
    _, token = await world.admin_token()
    user = world.account()
    path = f"/admin/users/{user.id}/two-factor-reset"
    assert (await world.call("POST", path, token=token, json={"acknowledged": True})).status_code == 404
