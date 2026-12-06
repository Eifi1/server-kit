"""The wire shapes (§4.2, §5.1, §6.1) and the coded refusals (§5.2)."""

from __future__ import annotations

import enum
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Literal

import pytest
from pydantic import ConfigDict, TypeAdapter, ValidationError

from eifi1_server_kit.auth import (
    AUTH_ERROR_STATUS,
    CONTRAST_MODES,
    MAX_NAME_LENGTH,
    PROFILE_NOT_NULLABLE,
    PROFILE_ZONE_FIELDS,
    TEXT_SIZES,
    AuthError,
    AuthErrorCode,
    LoginRequest,
    PasswordChangeChallenge,
    ProfileUpdate,
    RefreshRequest,
    RegisterRequest,
    SharedDeviceChoice,
    TokenResponse,
    TwoFactorChallenge,
    UserResponse,
    ZoneName,
    apply_zone_update,
)
from eifi1_server_kit.user_admin import AdminUserRow

ADA: dict[str, Any] = {
    "email": "ada@example.com",
    "password": "correct horse",
    "first_name": "Ada",
    "last_name": "Example",
}
CREATED = datetime(2026, 10, 6, 9, 0, tzinfo=UTC)


def _user(**changes: Any) -> dict[str, Any]:
    return {
        "id": 1,
        "email": "ada@example.com",
        "first_name": "Ada",
        "last_name": "Example",
        "locale": "en",
        "role": "MEMBER",
        "is_active": True,
        "created_at": CREATED,
        **changes,
    }


def test_register_normalises_and_trims() -> None:
    request = RegisterRequest(**{**ADA, "email": "  Ada+Kastlan@Example.COM ", "first_name": " Ada  "})
    assert request.email == "ada+kastlan@example.com", "lower-cased, the tag kept"
    assert request.first_name == "Ada"
    assert request.locale == "de-CH" and request.invite_token is None
    assert RegisterRequest(**ADA, locale="zh-Hans", invite_token="t").locale == "zh-Hans"


@pytest.mark.parametrize(
    "email",
    [
        "",
        "ada",
        "ada@",
        "@example.com",
        "ada@example",
        "ada@@example.com",
        "a da@example.com",
        "ada@example..com",
        "ada@.example.com",
        "ada@example.com.",
        "ada\x00@example.com",
        f"{'a' * 65}@example.com",
        f"ada@{'e' * 250}.com",
    ],
)
def test_register_refuses_an_implausible_address(email: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(**{**ADA, "email": email})


def test_unicode_and_tagged_addresses_are_plausible() -> None:
    assert RegisterRequest(**{**ADA, "email": "Zoë+kastlan@Bücher.example"}).email == "zoë+kastlan@bücher.example"


def test_the_password_rules_are_eight_characters_and_72_bytes() -> None:
    """§8 / rule 3: no rule of the kit's own beyond these."""
    with pytest.raises(ValidationError, match="at least 8"):
        RegisterRequest(**{**ADA, "password": "short"})
    assert RegisterRequest(**{**ADA, "password": "a" * 72}).password == "a" * 72
    with pytest.raises(ValidationError, match="at most 72 bytes"):
        RegisterRequest(**{**ADA, "password": "a" * 73})
    with pytest.raises(ValidationError, match="at most 72 bytes"):
        RegisterRequest(**{**ADA, "password": "ü" * 37})  # 74 bytes in 37 characters
    assert LoginRequest(email="ADA@example.com", password="x").email == "ada@example.com", "no minimum to sign in"
    with pytest.raises(ValidationError, match="at most 72 bytes"):
        LoginRequest(email="ada@example.com", password="a" * 73)


def test_the_sign_in_carries_the_shared_computer_choice() -> None:
    """``{email, password, shared_device}`` (0.27): ``false`` when the form leaves it out,
    so a client that predates the box signs in as before; a boolean, never ``null``."""
    ada = {"email": "ada@example.com", "password": "x"}
    assert LoginRequest.model_validate(ada).shared_device is False
    assert LoginRequest.model_validate({**ada, "shared_device": True}).shared_device is True
    assert LoginRequest.model_validate({**ada, "shared_device": False}).shared_device is False
    for bad in ("maybe", None, [True]):
        with pytest.raises(ValidationError, match="shared_device"):
            LoginRequest.model_validate({**ada, "shared_device": bad})


def test_a_passkey_sign_in_takes_the_choice_from_the_mixin() -> None:
    """The three apps' ``…/passkey/login/finish`` body, as they declare it, with the kit's
    field mixed in — Kurvenschmiede's forbids unknown fields, so it must declare it."""

    class PasskeyLoginFinishRequest(SharedDeviceChoice):
        model_config = ConfigDict(extra="forbid")

        challenge_token: str
        credential: dict[str, Any]

    finish = PasskeyLoginFinishRequest.model_validate({"challenge_token": "t", "credential": {}, "shared_device": True})
    assert finish.shared_device is True
    assert PasskeyLoginFinishRequest(challenge_token="t", credential={}).shared_device is False
    assert issubclass(LoginRequest, SharedDeviceChoice)


@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_names_are_1_to_120_characters_after_trimming(field: str) -> None:
    for bad in ("", "   ", "x" * (MAX_NAME_LENGTH + 1)):
        with pytest.raises(ValidationError):
            RegisterRequest(**{**ADA, field: bad})
    assert getattr(RegisterRequest(**{**ADA, field: f"  {'x' * MAX_NAME_LENGTH}  "}), field) == "x" * MAX_NAME_LENGTH
    assert getattr(RegisterRequest(**{**ADA, field: "李"}), field) == "李", "any script"


def test_register_refuses_what_the_form_never_decides() -> None:
    """§4.3: role and associations come from the invitation or the default, never the form."""
    for extra in ({"role": "ADMIN"}, {"company_id": 3}, {"display_name": "Ada"}):
        with pytest.raises(ValidationError, match="Extra inputs"):
            RegisterRequest(**{**ADA, **extra})
    with pytest.raises(ValidationError):
        RegisterRequest(**{**ADA, "locale": "German"})
    with pytest.raises(ValidationError):
        RegisterRequest(**{**ADA, "invite_token": ""})


def test_an_app_adds_its_fields_by_subclassing() -> None:
    class KastlanRegister(RegisterRequest):
        company_name: str | None = None

    assert KastlanRegister(**ADA, company_name="Example AG").company_name == "Example AG"
    with pytest.raises(ValidationError, match="Extra inputs"):
        KastlanRegister.model_validate({**ADA, "role": "ADMIN"})


def test_user_response_derives_display_name_and_name_incomplete() -> None:
    user = UserResponse(**_user())
    dumped = user.model_dump()
    assert dumped["display_name"] == "Ada Example" and dumped["name_incomplete"] is False
    assert UserResponse(**_user(locale="hu")).display_name == "Example Ada"
    migrated = UserResponse(**_user(first_name="Ada Lovelace", last_name=""))
    assert migrated.display_name == "Ada Lovelace" and migrated.name_incomplete
    assert dumped["email_verified"] is False and dumped["totp_enabled"] is False
    schema = UserResponse.model_json_schema(mode="serialization")
    assert schema["properties"]["display_name"]["readOnly"] is True
    assert "display_name" not in UserResponse.model_json_schema(mode="validation")["properties"]


def test_user_response_reads_an_orm_row_and_ignores_a_stale_display_name() -> None:
    class Row:
        id = 2
        email = "bob@example.com"
        first_name = "Bob"
        last_name = "Example"
        display_name = "Old Bob"
        locale = "zh"
        role = "MEMBER"
        is_active = True
        email_verified = True
        totp_enabled = True
        created_at = CREATED

    user = UserResponse.model_validate(Row())
    assert user.display_name == "Bob Example" and user.email_verified and user.totp_enabled


def test_a_demo_session_is_never_incomplete() -> None:
    """§3.3: keksdose overrides the hook with its ``is_demo``."""

    class KeksdoseUser(UserResponse):
        role: Literal["ADMIN", "MEMBER"]
        is_demo: bool = False

        def name_completion_exempt(self) -> bool:
            return self.is_demo

    assert KeksdoseUser(**_user(last_name="")).name_incomplete
    assert not KeksdoseUser(**_user(last_name="", is_demo=True)).name_incomplete
    with pytest.raises(ValidationError):
        KeksdoseUser(**_user(role="GUEST"))


def test_an_account_without_a_role_answers_null() -> None:
    """0.21, the kastlan reuse audit's proposal 12: a kastlan user in no company holds no
    role (its ``MeResponse.role: UserRole | None``)."""
    user = UserResponse(**_user(role=None))
    assert user.role is None and user.model_dump(mode="json")["role"] is None
    with pytest.raises(ValidationError, match="role"):
        UserResponse(**{key: value for key, value in _user().items() if key != "role"})
    schema = UserResponse.model_json_schema(mode="serialization")
    assert "role" in schema["required"], "always in the answer"
    assert {"type": "null"} in schema["properties"]["role"]["anyOf"]


def test_a_subclass_that_narrows_the_role_keeps_it_required_and_set() -> None:
    """keksdose's ``role: UserRole``: no ``None`` there, and the schema stays a string."""

    class Role(enum.StrEnum):
        ADMIN = "ADMIN"
        MEMBER = "MEMBER"

    class KeksdoseUser(UserResponse):
        role: Role

    assert KeksdoseUser(**_user()).role is Role.MEMBER
    with pytest.raises(ValidationError):
        KeksdoseUser(**_user(role=None))
    role = KeksdoseUser.model_json_schema(mode="serialization")["properties"]["role"]
    assert "anyOf" not in role and "role" in KeksdoseUser.model_json_schema()["required"]


def test_the_rosters_row_takes_no_role_too() -> None:
    """``AdminUserRow`` is the ``UserResponse`` core: kastlan's platform list names users in no
    company (it sent ``""``); ui-kit's ``UserRosterRow.role`` is ``string | null`` already."""
    row = AdminUserRow.model_validate(_user(role=None))
    assert row.role is None and row.model_dump(mode="json")["role"] is None


def test_token_response_is_generic_over_the_apps_user() -> None:
    plain = TokenResponse(access_token="a", user={"anything": 1})
    assert plain.refresh_token is None and plain.token_type == "bearer" and plain.user == {"anything": 1}
    typed = TokenResponse[UserResponse](access_token="a", refresh_token="r", user=_user(last_name=""))
    assert isinstance(typed.user, UserResponse)
    body = typed.model_dump(mode="json")
    assert body["refresh_token"] == "r"
    assert body["user"]["name_incomplete"] is True, "the sign-in answer carries it too (§3.3)"
    with pytest.raises(ValidationError):
        TokenResponse[UserResponse](access_token="a", user={"id": "x"})


def test_a_demo_session_says_when_it_ends_in_utc() -> None:
    """landing-demo §5.3: ``expires_at`` and ``demo_expires_at``, ISO-8601 in UTC, so the
    client counts down to an instant and never reads a local time in its own zone."""
    ends = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
    session = TokenResponse[UserResponse](access_token="a", user=_user(demo_expires_at=ends), expires_at=ends)
    body = session.model_dump(mode="json")
    assert body["refresh_token"] is None and body["expires_at"] == "2026-10-08T09:00:00Z"
    assert body["user"]["demo_expires_at"] == "2026-10-08T09:00:00Z"
    # A naive value (SQLite, kastlan's columns) is read as UTC; another zone is converted.
    naive = TokenResponse(access_token="a", user={}, expires_at=datetime(2026, 10, 8, 9, 0))
    assert naive.model_dump(mode="json")["expires_at"] == "2026-10-08T09:00:00Z"
    zurich = datetime(2026, 10, 8, 11, 0, tzinfo=timezone(timedelta(hours=2)))
    assert UserResponse(**_user(demo_expires_at=zurich)).demo_expires_at == ends
    # A real session and a real account leave them out.
    real = TokenResponse[UserResponse](access_token="a", refresh_token="r", user=_user())
    assert real.expires_at is None and real.user.demo_expires_at is None
    assert real.model_dump(mode="json")["user"]["demo_expires_at"] is None


def test_the_challenges_are_discriminated_by_their_field_name() -> None:
    assert TwoFactorChallenge(challenge_token="c").model_dump() == {"requires_2fa": True, "challenge_token": "c"}
    assert PasswordChangeChallenge(challenge_token="c").model_dump() == {
        "requires_password_change": True,
        "challenge_token": "c",
    }
    with pytest.raises(ValidationError):
        TwoFactorChallenge(requires_2fa=False, challenge_token="c")

    class KeksdoseChallenge(PasswordChangeChallenge):
        encrypted: bool = False

    assert KeksdoseChallenge(challenge_token="c", encrypted=True).model_dump()["encrypted"] is True


def test_profile_update() -> None:
    assert ProfileUpdate(locale="fr").model_dump(exclude_unset=True) == {"locale": "fr"}
    assert ProfileUpdate(first_name=" Ada ", last_name="Example").first_name == "Ada"
    with pytest.raises(ValidationError, match="Extra inputs"):
        ProfileUpdate.model_validate({"role": "ADMIN"})
    with pytest.raises(ValidationError, match="Extra inputs"):
        ProfileUpdate.model_validate({"display_name": "Ada"})
    for field in ("first_name", "last_name", "locale"):
        with pytest.raises(ValidationError, match="cannot be null"):
            ProfileUpdate.model_validate({field: None})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"first_name": "  "})
    with pytest.raises(ValidationError, match="valid dictionary"):
        ProfileUpdate.model_validate(["first_name", None])


def test_the_text_size_and_contrast_vocabularies_are_the_contracts() -> None:
    """text-size §10.6: three sizes, and "system" as a stored contrast value."""
    assert TEXT_SIZES == ("normal", "large", "xlarge")
    assert CONTRAST_MODES == ("system", "standard", "more")


def test_the_account_carries_its_text_size_and_contrast() -> None:
    """``/auth/me`` answers both, ``None`` while never chosen (text-size §6)."""
    fresh = UserResponse(**_user())
    assert (fresh.text_size, fresh.contrast) == (None, None)
    chosen = UserResponse(**_user(text_size="xlarge", contrast="system")).model_dump()
    assert (chosen["text_size"], chosen["contrast"]) == ("xlarge", "system")
    with pytest.raises(ValidationError):
        UserResponse(**_user(text_size="huge"))
    with pytest.raises(ValidationError):
        UserResponse(**_user(contrast="high"))


def test_the_profile_update_writes_them_alone_and_never_clears_them() -> None:
    """A pick writes one field; an explicit null is refused — "System" is the way back
    (text-size §10.6, settings §6.1 rule 3)."""
    for size in TEXT_SIZES:
        assert ProfileUpdate(text_size=size).model_dump(exclude_unset=True) == {"text_size": size}
    for mode in CONTRAST_MODES:
        assert ProfileUpdate(contrast=mode).model_dump(exclude_unset=True) == {"contrast": mode}
    assert {"text_size", "contrast"} <= set(PROFILE_NOT_NULLABLE)
    for field in ("text_size", "contrast"):
        with pytest.raises(ValidationError, match="cannot be null"):
            ProfileUpdate.model_validate({field: None})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"text_size": "Large"})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"contrast": "high"})


@pytest.mark.parametrize(
    ("code", "status_code"),
    [
        (AuthErrorCode.INVALID_CREDENTIALS, 401),
        (AuthErrorCode.REGISTRATION_CLOSED, 403),
        (AuthErrorCode.EMAIL_TAKEN, 409),
        (AuthErrorCode.INVITATION_INVALID, 400),
        (AuthErrorCode.INVITATION_EXPIRED, 400),
        (AuthErrorCode.TOKEN_INVALID, 400),
        (AuthErrorCode.TOKEN_EXPIRED, 400),
        (AuthErrorCode.SESSION_ENDED, 401),
        (AuthErrorCode.NOT_SIGNED_IN, 401),
        (AuthErrorCode.ADMIN_REQUIRED, 403),
        (AuthErrorCode.PASSWORD_UNCHANGED, 400),
        (AuthErrorCode.PASSWORD_CHANGE_NOT_REQUIRED, 409),
        (AuthErrorCode.EMAIL_UNCHANGED, 400),
        (AuthErrorCode.EMAIL_CHANGE_NOT_PENDING, 404),
        (AuthErrorCode.MAIL_NOT_SENT, 503),
        (AuthErrorCode.PASSKEY_REFUSED, 401),
        (AuthErrorCode.PASSKEY_REGISTRATION_REFUSED, 400),
        (AuthErrorCode.PASSKEY_NOT_FOUND, 404),
        (AuthErrorCode.SESSION_NOT_FOUND, 404),
        (AuthErrorCode.INVITATION_NOT_FOUND, 404),
        (AuthErrorCode.INVITATION_CLOSED, 409),
        (AuthErrorCode.INVITATION_SCOPE_INVALID, 400),
    ],
)
def test_auth_errors_carry_their_code_and_status(code: AuthErrorCode, status_code: int) -> None:
    error = AuthError(code)
    assert isinstance(error, ValueError)
    assert (error.code, error.status_code) == (code, status_code) == (code, AUTH_ERROR_STATUS[code])
    assert str(error) and str(code) == code.value
    assert str(AuthError(code, "More words")) == "More words"


def test_auth_error_takes_the_wire_value_too() -> None:
    error = AuthError("email_taken")  # type: ignore[arg-type]
    assert error.code is AuthErrorCode.EMAIL_TAKEN and str(error) == "Email already registered"
    with pytest.raises(ValueError, match="not a valid AuthErrorCode"):
        AuthError("nope")  # type: ignore[arg-type]


def test_a_refresh_refusal_is_session_ended_a_401() -> None:
    """auth §11.2, decision 7: every definitive refusal of ``/auth/refresh`` is one coded
    401, in Kurvenschmiede's words (``TokenRefusal.ENDED``)."""
    error = AuthError(AuthErrorCode.SESSION_ENDED)
    assert (error.status_code, str(error.code)) == (401, "session_ended")
    assert str(error) == "This session has ended. Please sign in again."
    assert str(AuthError(AuthErrorCode.SESSION_ENDED, "Wrong token type")) == "Wrong token type"


def test_the_refresh_request_takes_any_text() -> None:
    """``{refresh_token}``, as the three apps had it. No length rule: an empty token is the
    route's 401, never a 422, which the client would read as transient (auth §11.2)."""
    assert RefreshRequest(refresh_token="eyJ.x.y").refresh_token == "eyJ.x.y"
    assert RefreshRequest.model_validate({"refresh_token": ""}).refresh_token == ""
    with pytest.raises(ValidationError):
        RefreshRequest.model_validate({})
    with pytest.raises(ValidationError):
        RefreshRequest.model_validate({"refresh_token": None})


# --- the zone on the account (notifications §10.3, 0.16) --------------------------------------


def test_the_account_answers_its_devices_zone_and_no_pick() -> None:
    """Amended 2026-10-20 (Marcel): the zone is automatic only, so there is no ``timezone``."""
    answer = UserResponse.model_validate(_user() | {"timezone": "Europe/Paris", "device_timezone": "Asia/Tokyo"})
    dumped = answer.model_dump()
    assert dumped["device_timezone"] == "Asia/Tokyo"
    assert "timezone" not in dumped, "no pick is answered, even where a column is left over"
    assert UserResponse.model_validate(_user()).device_timezone is None, "an app without the column answers None"


def test_a_stale_zone_pick_is_refused_from_0_18_and_the_device_report_is_never_null() -> None:
    """A 0.45 bundle's picker still sends ``{timezone}``: ignored in 0.16 and 0.17, refused
    from 0.18 as any unknown field is (a 422)."""
    for sent in ({"timezone": "Europe/Zurich", "locale": "en"}, {"timezone": None}):
        with pytest.raises(ValidationError, match="Extra inputs") as caught:
            ProfileUpdate.model_validate(sent)
        assert [error["loc"] for error in caught.value.errors()] == [("timezone",)]
    assert ProfileUpdate.model_validate({"device_timezone": "Europe/Zurich"}).device_timezone == "Europe/Zurich"
    assert "device_timezone" in PROFILE_NOT_NULLABLE
    with pytest.raises(ValidationError, match="device_timezone cannot be null"):
        ProfileUpdate.model_validate({"device_timezone": None})


@pytest.mark.parametrize("name", ["Mars/Olympus", "Europe", "../etc/passwd", "Europe/" + "x" * 60, "", 42])
def test_a_report_drops_a_zone_this_server_does_not_know_as_sign_up_does(name: object) -> None:
    """0.17.0 (Kurvenschmiede round 048): a browser whose tzdata is newer than the server's
    names a zone this server doesn't know. Refusing it failed the report on every start
    (silently: the client swallows it), so it is dropped — left unset, never written — as
    ``RegisterRequest`` drops it; the rest of the PATCH still applies."""
    patch = ProfileUpdate.model_validate({"device_timezone": name, "locale": "en"})
    assert patch.model_fields_set == {"locale"}, "dropped, not refused, and not written"
    assert patch.device_timezone is None
    account = _Account()
    assert apply_zone_update(account, patch, is_demo=False) == {}
    assert account.device_timezone is None
    with pytest.raises(ValidationError, match="device_timezone cannot be null"):
        ProfileUpdate.model_validate({"device_timezone": None, "locale": "en"})


@pytest.mark.parametrize("name", ["Mars/Olympus", "Europe", "../etc/passwd", "Europe/" + "x" * 60])
def test_the_zone_name_type_still_refuses_an_unknown_zone(name: str) -> None:
    """``ZoneName`` itself is unchanged: an app's own field typed with it is still a 422."""
    assert TypeAdapter(ZoneName).validate_python("Europe/Zurich") == "Europe/Zurich"
    with pytest.raises(ValidationError):
        TypeAdapter(ZoneName).validate_python(name)


def test_a_sign_up_drops_a_device_zone_this_server_does_not_know() -> None:
    assert RegisterRequest.model_validate(ADA | {"device_timezone": "Asia/Tokyo"}).device_timezone == "Asia/Tokyo"
    assert RegisterRequest.model_validate(ADA | {"device_timezone": "Mars/Olympus"}).device_timezone is None
    assert RegisterRequest.model_validate(ADA | {"device_timezone": 42}).device_timezone is None
    assert RegisterRequest.model_validate(ADA).device_timezone is None


class _Account:
    device_timezone: str | None = None


def test_the_zone_update_writes_the_report_and_nothing_for_a_demo() -> None:
    account = _Account()
    patch = ProfileUpdate.model_validate({"device_timezone": "Asia/Tokyo"})
    assert apply_zone_update(account, patch, is_demo=False) == {"device_timezone": "Asia/Tokyo"}
    assert account.device_timezone == "Asia/Tokyo"
    row: dict[str, object] = {}
    assert apply_zone_update(row, ProfileUpdate.model_validate({"locale": "en"}), is_demo=False) == {}
    assert row == {}, "left out keeps"
    assert apply_zone_update(row, patch, is_demo=False) == {"device_timezone": "Asia/Tokyo"}
    assert row == {"device_timezone": "Asia/Tokyo"}
    demo = _Account()
    assert apply_zone_update(demo, patch, is_demo=True) == {}
    assert demo.device_timezone is None
    assert PROFILE_ZONE_FIELDS == ("device_timezone",)


def test_registering_on_a_shared_computer_says_so() -> None:
    """0.27 (Marcel 2026-11-13): registering starts a session, so it carries the choice too;
    ``false`` when the form leaves it out."""
    from eifi1_server_kit.auth import RegisterRequest

    form = {"email": "ada@example.com", "password": "correct horse battery", "first_name": "Ada", "last_name": "L"}
    assert RegisterRequest.model_validate(form).shared_device is False
    assert RegisterRequest.model_validate({**form, "shared_device": True}).shared_device is True


# --- one name may be enough (0.36, keksdose's Simple/Enhanced round) -----------------------------


class _OneNameRegister(RegisterRequest):
    last_name_required = False


class _OneNameProfile(ProfileUpdate):
    last_name_required = False


class _OneNameUser(UserResponse):
    last_name_required = False


def _errors(model: type[Any], data: dict[str, Any]) -> list[dict[str, Any]]:
    with pytest.raises(ValidationError) as caught:
        model.model_validate(data)
    return [{key: error[key] for key in ("type", "loc", "msg", "input", "ctx")} for error in caught.value.errors()]


@pytest.mark.parametrize("empty", ["", "   "])
def test_an_empty_last_name_is_refused_as_in_0_35_while_the_knob_is_left_alone(empty: str) -> None:
    """The refusal :data:`PersonName` answered, field for field: an app that sets nothing
    answers its 422s as before."""
    expected = [
        {
            "type": "string_too_short",
            "loc": ("last_name",),
            "msg": "String should have at least 1 character",
            "input": empty,
            "ctx": {"min_length": 1},
        }
    ]
    assert RegisterRequest.last_name_required is ProfileUpdate.last_name_required is True
    assert _errors(RegisterRequest, {**ADA, "last_name": empty}) == expected
    assert _errors(ProfileUpdate, {"last_name": empty}) == expected
    assert _errors(RegisterRequest, {**ADA, "first_name": empty})[0]["loc"] == ("first_name",)


def test_where_one_name_is_enough_the_sign_up_takes_an_empty_last_name() -> None:
    """The key stays required (the kit's form sends ``""``); still trimmed, still at most 120."""
    assert _OneNameRegister.model_validate({**ADA, "last_name": "  "}).last_name == ""
    assert _OneNameRegister.model_validate({**ADA, "last_name": " Example "}).last_name == "Example"
    with pytest.raises(ValidationError, match="last_name"):
        _OneNameRegister.model_validate({key: value for key, value in ADA.items() if key != "last_name"})
    with pytest.raises(ValidationError, match="at most 120"):
        _OneNameRegister.model_validate({**ADA, "last_name": "x" * (MAX_NAME_LENGTH + 1)})
    with pytest.raises(ValidationError, match="at least 1"):
        _OneNameRegister.model_validate({**ADA, "first_name": ""})


def test_where_one_name_is_enough_the_profile_may_clear_the_last_name() -> None:
    assert _OneNameProfile.model_validate({"last_name": ""}).model_dump(exclude_unset=True) == {"last_name": ""}
    assert _OneNameProfile.model_validate({"last_name": " Byron "}).last_name == "Byron"
    with pytest.raises(ValidationError, match="last_name cannot be null"):
        _OneNameProfile.model_validate({"last_name": None})
    with pytest.raises(ValidationError):
        _OneNameProfile.model_validate({"first_name": ""})


def test_the_json_schema_says_what_the_knob_says() -> None:
    """Left alone, ``minLength`` 1 as :data:`PersonName` wrote it (0.35's schema); one name
    enough, none."""
    register = RegisterRequest.model_json_schema()["properties"]["last_name"]
    assert register == {"maxLength": MAX_NAME_LENGTH, "minLength": 1, "title": "Last Name", "type": "string"}
    profile = ProfileUpdate.model_json_schema()["properties"]["last_name"]["anyOf"]
    assert profile == [{"maxLength": MAX_NAME_LENGTH, "minLength": 1, "type": "string"}, {"type": "null"}]
    assert "minLength" not in _OneNameRegister.model_json_schema()["properties"]["last_name"]
    assert "minLength" not in _OneNameProfile.model_json_schema()["properties"]["last_name"]["anyOf"][0]


def test_where_one_name_is_enough_the_account_is_complete_with_a_first_name() -> None:
    """``UserCore``'s knob: ``/auth/me``'s and the roster's ``name_incomplete`` follow it."""

    class OneNameRow(AdminUserRow):
        last_name_required = False

    assert UserResponse(**_user(last_name="")).name_incomplete, "the kit's default, as in 0.35"
    one = _OneNameUser(**_user(last_name=""))
    assert not one.name_incomplete and one.display_name == "Ada"
    assert _OneNameUser(**_user(first_name=" ", last_name="Example")).name_incomplete
    assert AdminUserRow.model_validate(_user(last_name="")).name_incomplete
    assert not OneNameRow.model_validate(_user(last_name="")).model_dump()["name_incomplete"]


# --- the feature level and areas (0.36, keksdose's names) ------------------------------------


class _Features(ProfileUpdate):
    feature_levels = ("simple", "enhanced")
    feature_area_ids = ("shopping", "assets", "tax")


def test_the_account_answers_its_feature_level_and_areas_and_none_without_the_columns() -> None:
    assert (UserResponse(**_user()).feature_level, UserResponse(**_user()).feature_areas) == (None, None)

    class Row:
        id = 2
        email = "bob@example.com"
        first_name = "Bob"
        last_name = "Example"
        locale = "en"
        role = "MEMBER"
        is_active = True
        created_at = CREATED
        feature_level = "enhanced"
        feature_areas = ("tax",)

    dumped = UserResponse.model_validate(Row()).model_dump(mode="json")
    assert (dumped["feature_level"], dumped["feature_areas"]) == ("enhanced", ["tax"])
    assert AdminUserRow.model_validate(Row()).feature_level == "enhanced"


def test_the_profile_takes_a_level_and_areas_the_app_offers() -> None:
    patch = _Features.model_validate({"feature_level": "simple", "feature_areas": ["tax", "shopping"]})
    assert patch.model_dump(exclude_unset=True) == {"feature_level": "simple", "feature_areas": ["shopping", "tax"]}
    assert _Features.model_validate({"feature_areas": []}).feature_areas == [], "none at all is a choice"
    assert _Features.model_validate({"locale": "en"}).model_fields_set == {"locale"}, "left out keeps"
    assert {"feature_level", "feature_areas"} <= set(PROFILE_NOT_NULLABLE)


@pytest.mark.parametrize(
    ("sent", "message"),
    [
        ({"feature_level": "expert"}, "feature_level must be one of simple, enhanced"),
        ({"feature_level": "Simple"}, "feature_level must be one of simple, enhanced"),
        ({"feature_areas": ["tax", "garden"]}, "feature_areas must be among shopping, assets, tax"),
        ({"feature_areas": ["tax", "tax"]}, "feature_areas names each area once"),
        ({"feature_level": None}, "feature_level cannot be null"),
        ({"feature_areas": None}, "feature_areas cannot be null"),
        ({"feature_areas": "tax"}, "valid list"),
    ],
)
def test_the_profile_refuses_what_the_app_does_not_offer(sent: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _Features.model_validate(sent)


@pytest.mark.parametrize(
    ("sent", "message"),
    [
        ({"feature_level": "simple"}, "this app keeps no feature level"),
        ({"feature_areas": []}, "this app keeps no feature areas"),
    ],
)
def test_without_the_knobs_the_profile_takes_no_feature_field(sent: dict[str, Any], message: str) -> None:
    """An app that sets nothing has no such column: sending the field at all is a 422."""
    assert ProfileUpdate.feature_levels is ProfileUpdate.feature_area_ids is None
    (error,) = _errors(ProfileUpdate, sent)
    assert error["type"] == "value_error" and error["loc"] == (next(iter(sent)),)
    assert message in error["msg"]


def test_the_json_schema_names_the_feature_fields_only_where_the_app_offers_them() -> None:
    plain = ProfileUpdate.model_json_schema()["properties"]
    assert "feature_level" not in plain and "feature_areas" not in plain, "0.35's schema"
    offered = _Features.model_json_schema()["properties"]
    assert offered["feature_level"]["anyOf"][0] == {"enum": ["simple", "enhanced"], "type": "string"}
    assert offered["feature_areas"]["anyOf"][0] == {
        "items": {"enum": ["shopping", "assets", "tax"], "type": "string"},
        "type": "array",
        "uniqueItems": True,
    }
