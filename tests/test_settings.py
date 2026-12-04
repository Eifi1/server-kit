"""Settings on the server (settings contract §6): one PATCH rule, and the account's language."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from eifi1_server_kit.auth import PROFILE_NOT_NULLABLE, ProfileUpdate
from eifi1_server_kit.errors import CONTRACT_ERRORS, install_contract_error_handlers
from eifi1_server_kit.settings import (
    MIN_SECRET_LENGTH,
    PATCH_NULL_CODE,
    PLACEHOLDER_SECRET,
    PatchNullError,
    StartupRefusedError,
    apply_patch,
    canonical_locale,
    check_startup,
    distinct_secrets_problems,
    is_deployed,
    parse_accept_language,
    profile_update_model,
    secret_problems,
)

#: kastlan's UI languages, in its menu's order.
KASTLAN = ("de-CH", "en", "fr", "it")
#: Kurvenschmiede's seven.
KURVENSCHMIEDE = ("de-CH", "en", "es", "fr", "it", "hu", "zh")


@dataclass
class _User:
    first_name: str = "Ada"
    last_name: str = "Example"
    locale: str = "en"


class _CompanySettings(BaseModel):
    """kastlan's company settings: two fields that can't be empty, one that clears."""

    model_config = ConfigDict(extra="forbid")

    default_language: str | None = None
    default_account_country: str | None = None
    qr_iban: str | None = None


class _Preferences(BaseModel):
    """keksdose's push preferences: ``null`` resets a type to its default."""

    model_config = ConfigDict(extra="forbid")

    overspend: bool | None = None
    digest: bool | None = None


# ── apply_patch (§6.1) ──────────────────────────────────────────────────────


def test_an_omitted_field_keeps_its_value() -> None:
    user = _User()
    written = apply_patch(user, ProfileUpdate(locale="fr"), not_nullable=PROFILE_NOT_NULLABLE)
    assert written == {"locale": "fr"}
    assert (user.first_name, user.last_name, user.locale) == ("Ada", "Example", "fr")


def test_an_explicit_null_clears_a_nullable_field() -> None:
    row: dict[str, Any] = {"default_language": "de-CH", "default_account_country": "CH", "qr_iban": "CH93…"}
    body = _CompanySettings.model_validate({"qr_iban": None, "default_language": "fr"})
    written = apply_patch(row, body, not_nullable=("default_language", "default_account_country"))
    assert written == {"default_language": "fr", "qr_iban": None}, "in the model's order"
    assert row == {"default_language": "fr", "default_account_country": "CH", "qr_iban": None}


def test_a_null_on_a_field_that_cant_be_empty_is_a_422_and_writes_nothing() -> None:
    row: dict[str, Any] = {"default_language": "de-CH", "default_account_country": "CH", "qr_iban": "x"}
    body = _CompanySettings.model_validate({"qr_iban": None, "default_account_country": None, "default_language": None})
    with pytest.raises(PatchNullError) as caught:
        apply_patch(row, body, not_nullable=("default_language", "default_account_country"))
    error = caught.value
    assert isinstance(error, ValueError) and error.status_code == 422 and error.code == PATCH_NULL_CODE
    assert error.fields == ("default_language", "default_account_country")
    assert error.extra == {"fields": ["default_language", "default_account_country"]}
    assert str(error) == "default_language, default_account_country cannot be null; leave them out to keep them"
    assert row == {"default_language": "de-CH", "default_account_country": "CH", "qr_iban": "x"}, "nothing written"
    assert str(PatchNullError(["locale"])) == "locale cannot be null; leave it out to keep it"


def test_a_null_resets_to_the_fields_default_where_one_is_given() -> None:
    """keksdose's ``/push/preferences``: ``null`` resets a type to its default, not to NULL."""
    row: dict[str, Any] = {"overspend": False, "digest": False}
    written = apply_patch(
        row,
        _Preferences.model_validate({"overspend": None, "digest": True}),
        not_nullable=(),
        defaults={"overspend": True},
    )
    assert written == {"overspend": True, "digest": True} and row == written
    # A field without a default in `defaults` still clears to None.
    assert apply_patch({}, _Preferences.model_validate({"digest": None}), not_nullable=()) == {"digest": None}


def test_put_bodies_follow_the_same_rule() -> None:
    """The rule is about the body, not the verb: a PUT body leaves out what it doesn't send."""
    row: dict[str, Any] = {"overspend": True, "digest": True}
    apply_patch(row, _Preferences.model_validate({"digest": False}), not_nullable=())
    assert row == {"overspend": True, "digest": False}


def test_a_model_that_lets_unknown_fields_through_is_refused() -> None:
    class Loose(BaseModel):
        digest: bool | None = None

    with pytest.raises(TypeError, match="extra='forbid'"):
        apply_patch({}, Loose(digest=True), not_nullable=())


def test_a_typo_in_the_guard_is_a_programming_error() -> None:
    body = _CompanySettings(default_language="fr")
    with pytest.raises(ValueError, match="no such field on _CompanySettings: default_langauge"):
        apply_patch({}, body, not_nullable=("default_langauge",))
    with pytest.raises(ValueError, match="no such field"):
        apply_patch({}, body, not_nullable=(), defaults={"colour": "teal"})
    with pytest.raises(ValueError, match="not both: qr_iban"):
        apply_patch({}, body, not_nullable=("qr_iban",), defaults={"qr_iban": ""})
    with pytest.raises(ValueError, match="no such field on _CompanySettings: types"):
        apply_patch({}, body, not_nullable=(), skip=("types",))
    with pytest.raises(ValueError, match="no default: qr_iban"):
        apply_patch({}, body, not_nullable=(), skip=("qr_iban",), defaults={"qr_iban": ""})


def test_a_skipped_field_is_checked_for_null_but_left_to_the_caller() -> None:
    """Notifications' ``types`` (``skip=SETTINGS_SKIP``): a null on it is refused with the
    others, before anything is written; a value is neither written nor answered."""
    row: dict[str, Any] = {"default_language": "de-CH", "default_account_country": "CH", "qr_iban": "x"}
    body = _CompanySettings.model_validate({"default_language": "fr", "qr_iban": None})
    written = apply_patch(row, body, not_nullable=("default_language",), skip=("default_language",))
    assert written == {"qr_iban": None}
    assert row == {"default_language": "de-CH", "default_account_country": "CH", "qr_iban": None}
    refused = _CompanySettings.model_validate({"default_language": None, "qr_iban": "y"})
    with pytest.raises(PatchNullError) as caught:
        apply_patch(row, refused, not_nullable=("default_language",), skip=("default_language",))
    assert caught.value.fields == ("default_language",)
    assert row["qr_iban"] is None, "nothing written"
    # A skipped field that may be null is simply left out.
    cleared = _CompanySettings.model_validate({"default_language": None})
    assert apply_patch(row, cleared, not_nullable=(), skip=("default_language",)) == {}


def test_no_object_when_every_field_is_skipped() -> None:
    """kastlan's 0.36 finding 3: a body whose every field has its own code has nothing to
    write onto, so it passes ``None`` instead of a throwaway object. Rule 3 still holds."""
    sent = _Preferences.model_validate({"overspend": True, "digest": None})
    assert apply_patch(None, sent, not_nullable=("overspend",), skip=("overspend", "digest")) == {}
    assert apply_patch(None, _Preferences(), not_nullable=(), skip=("overspend", "digest")) == {}
    refused = _Preferences.model_validate({"overspend": None})
    with pytest.raises(PatchNullError) as caught:
        apply_patch(None, refused, not_nullable=("overspend",), skip=("overspend", "digest"))
    assert caught.value.fields == ("overspend",)


def test_no_object_with_a_field_to_write_is_a_programming_error() -> None:
    """Raised up front, whatever the body sent, so a test meets it on the first call: a
    write onto nothing would be lost."""
    with pytest.raises(TypeError, match=r"every field of _Preferences is skipped; not skipped: digest$"):
        apply_patch(None, _Preferences(), not_nullable=(), skip=("overspend",))
    only_skipped = _CompanySettings.model_validate({"default_language": "fr"})
    with pytest.raises(TypeError, match=r"not skipped: default_account_country, qr_iban$"):
        apply_patch(None, only_skipped, not_nullable=(), skip=("default_language",))
    # A typo in skip is named first: it is why a field looks unskipped.
    with pytest.raises(ValueError, match="no such field on _Preferences: digets"):
        apply_patch(None, _Preferences(), not_nullable=(), skip=("overspend", "digets"))


async def test_the_refusal_is_answered_with_its_code_and_fields() -> None:
    assert PatchNullError in CONTRACT_ERRORS

    async def patch(_request: Request) -> None:
        # model_construct: a body whose model has no null check of its own.
        body = ProfileUpdate.model_construct(_fields_set={"first_name"}, first_name=None)
        apply_patch(_User(), body, not_nullable=PROFILE_NOT_NULLABLE)

    app = Starlette(routes=[Route("/auth/me", patch, methods=["PATCH"])])
    install_contract_error_handlers(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.patch("/auth/me")
    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": "first_name cannot be null; leave it out to keep it",
            "code": "not_nullable",
            "fields": ["first_name"],
        },
    )


# ── canonical_locale (§6.2) ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("de-CH", "de-CH"),
        ("de_ch", "de-CH"),
        ("DE-ch", "de-CH"),
        ("  en  ", "en"),
        ("EN", "en"),
        # The language's offered tag: one German.
        ("de", "de-CH"),
        ("de-DE", "de-CH"),
        ("de-AT", "de-CH"),
        ("fr-CH", "fr"),
        ("it_IT", "it"),
        ("en-GB", "en"),
        # Not offered, empty, or no tag at all.
        ("pt", None),
        ("hu", None),
        ("", None),
        (None, None),
        ("e", None),
        ("de-CH; DROP", None),
        ("*", None),
        ("de--CH", None),
    ],
)
def test_canonical_locale(tag: str | None, expected: str | None) -> None:
    assert canonical_locale(tag, KASTLAN) == expected


def test_canonical_locale_answers_the_apps_own_spelling() -> None:
    assert canonical_locale("zh-hans", ("de-CH", "zh-Hans")) == "zh-Hans"
    assert canonical_locale("zh", ("de-CH", "zh-Hans")) == "zh-Hans"
    # Kurvenschmiede's retired Germans are read as its one German.
    assert canonical_locale("de-informal", KURVENSCHMIEDE) == "de-CH"
    assert canonical_locale("de-CH-informal", KURVENSCHMIEDE) == "de-CH"
    # With two offered tags of one language, the first offered wins.
    assert canonical_locale("en", ("en-GB", "en-US")) == "en-GB"
    assert canonical_locale("en-us", ("en-GB", "en-US")) == "en-US"
    # A bare offered language answers its regional variants.
    assert canonical_locale("es-419", KURVENSCHMIEDE) == "es"


def test_offered_is_a_sequence_of_tags() -> None:
    with pytest.raises(TypeError, match="not one tag"):
        canonical_locale("de", "de-CH")
    with pytest.raises(ValueError, match="at least one"):
        canonical_locale("de", ())


# ── parse_accept_language (§6.2) ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("fr-CH, fr;q=0.9, en;q=0.8, de;q=0.7, *;q=0.5", "fr"),
        ("en-US,en;q=0.9", "en"),
        ("pt-BR, de-DE;q=0.4", "de-CH"),
        ("it;q=0.2, en;q=0.9", "en"),
        # Equal q: the earlier entry.
        ("it, fr", "it"),
        ("it;q=0.5, fr;q=0.5", "it"),
        # q=0 is "not this one"; a malformed q is skipped, not trusted.
        ("en;q=0, fr;q=0.1", "fr"),
        ("en;q=abc, fr;q=0.1", "fr"),
        ("en;q=2, fr;q=0.1", "fr"),
        ("en;q=nan, fr;q=0.1", "fr"),
        ("en; Q=0.3 , fr;q=0.2", "en"),
        ("en;level=1, fr;q=0.9", "en"),
        # Nothing offered, the wildcard alone, or nothing at all.
        ("pt, es", None),
        ("*", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_accept_language(header: str | None, expected: str | None) -> None:
    assert parse_accept_language(header, KASTLAN) == expected


def test_parse_accept_language_checks_offered_even_for_a_wildcard() -> None:
    with pytest.raises(TypeError):
        parse_accept_language("*", "de-CH")


# ── ProfileUpdate with the app's languages (§7.2) ───────────────────────────


def test_profile_update_model_keeps_everything_and_canonicalises_the_locale() -> None:
    model = profile_update_model(KASTLAN)
    assert issubclass(model, ProfileUpdate) and model.__name__ == "ProfileUpdate"
    assert model.offered_locales == KASTLAN
    assert model(locale="de_ch").locale == "de-CH"
    assert model.model_validate({"locale": "DE"}).locale == "de-CH"
    assert model.model_validate({"locale": "en-GB", "first_name": " Ada "}).model_dump(exclude_unset=True) == {
        "locale": "en",
        "first_name": "Ada",
    }
    with pytest.raises(ValidationError, match="locale must be one of de-CH, en, fr, it"):
        model.model_validate({"locale": "pt"})
    with pytest.raises(ValidationError, match="locale must be one of"):
        model.model_validate({"locale": "not a tag"})
    # Today's rules stay: unknown fields and nulls refused, a non-string still a type error.
    with pytest.raises(ValidationError, match="Extra inputs"):
        model.model_validate({"role": "ADMIN"})
    with pytest.raises(ValidationError, match="cannot be null"):
        model.model_validate({"locale": None})
    with pytest.raises(ValidationError, match="valid string"):
        model.model_validate({"locale": 7})
    assert profile_update_model(KURVENSCHMIEDE, name="KsProfileUpdate").__name__ == "KsProfileUpdate"


def test_an_app_that_adds_fields_subclasses_and_sets_the_knob() -> None:
    class KeksdoseProfileUpdate(ProfileUpdate):
        offered_locales = ("de-CH", "en")
        reporting_currency: str | None = None

    update = KeksdoseProfileUpdate.model_validate({"locale": "de", "reporting_currency": None})
    assert update.locale == "de-CH" and update.model_fields_set == {"locale", "reporting_currency"}
    user: dict[str, Any] = {"locale": "en", "reporting_currency": "CHF"}
    apply_patch(user, update, not_nullable=PROFILE_NOT_NULLABLE)
    assert user == {"locale": "de-CH", "reporting_currency": None}


def test_the_plain_profile_update_checks_only_the_shape_as_before() -> None:
    assert ProfileUpdate.offered_locales is None
    assert ProfileUpdate(locale="pt").locale == "pt"
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"locale": "de_ch"})


# --- the app's secrets at start (0.21) ------------------------------------------------------

STRONG = "4f9c2b7e1d8a6f3c0b5e9d2a7c4f1e8b"  # 32 hex characters, 128 bits


def test_the_floor_is_kastlans_32() -> None:
    assert MIN_SECRET_LENGTH == 32


def test_a_strong_secret_has_no_problem() -> None:
    assert secret_problems(STRONG) == []
    assert secret_problems(STRONG + "\n") == [], "a pasted payload's newline is no problem"
    assert secret_problems("x" * 8, min_length=8) == []


@pytest.mark.parametrize("value", [None, "", "   ", "\n"])
def test_a_secret_not_set_is_said_once(value: str | None) -> None:
    assert secret_problems(value, name="KASTLAN_JWT_SECRET") == ["KASTLAN_JWT_SECRET is not set"]


@pytest.mark.parametrize(
    "value",
    [
        # keksdose's INSECURE_JWT_SECRETS (infrastructure/settings.py:21-28), every one
        "dev-secret-change-me",
        "change-me-in-production",
        "change-me-to-a-long-random-string",
        "CHANGE_ME_openssl_rand_hex_32",
        # kastlan's: the code default and its .env.example line, both longer than 32
        "change-me-in-production-insecure-dev-default",
        "change-me-to-a-long-random-string-min-32-chars",
        "please-CHANGEME-before-deploying-this-to-anywhere",
        "Change_Me_" + STRONG,
    ],
)
def test_a_placeholder_is_refused_at_any_length(value: str) -> None:
    problems = secret_problems(value, name="JWT secret")
    assert "JWT secret is a placeholder, public in the repository" in problems
    assert all(value not in problem for problem in problems), "the value never reaches a log"


def test_the_apps_own_placeholders() -> None:
    """kastlan's seal key template line says no "change me", and copies of it survive."""
    seal = "another-long-random-string-min-32-chars"
    assert secret_problems(seal) == []
    assert secret_problems(seal, name="KASTLAN_TOTP_SEAL_KEY", placeholders={seal}) == [
        "KASTLAN_TOTP_SEAL_KEY is a placeholder, public in the repository"
    ]


def test_a_short_secret_says_how_short() -> None:
    assert secret_problems("s3cr3t", name="KASTLAN_JWT_SECRET") == [
        "KASTLAN_JWT_SECRET is too short (6 characters; at least 32)"
    ]
    assert secret_problems(STRONG[:31]) == ["The secret is too short (31 characters; at least 32)"]
    assert secret_problems(STRONG, min_length=64) == ["The secret is too short (32 characters; at least 64)"]


def test_a_short_placeholder_says_both() -> None:
    assert secret_problems("changeme") == [
        "The secret is a placeholder, public in the repository",
        "The secret is too short (8 characters; at least 32)",
    ]


def test_the_pattern_is_searched_without_case() -> None:
    assert PLACEHOLDER_SECRET.search("x-ChAnGe_Me-y")
    assert not PLACEHOLDER_SECRET.search("change-it-me")


# ── the startup gate (0.33, round A of the kit inventory A5) ──────────────────────────────


def test_a_secret_str_is_checked_as_its_text() -> None:
    assert secret_problems(SecretStr(STRONG)) == []
    assert secret_problems(SecretStr(""), name="X_JOBS_TOKEN") == ["X_JOBS_TOKEN is not set"]
    assert secret_problems(SecretStr("change-me"), name="X") == [
        "X is a placeholder, public in the repository",
        "X is too short (9 characters; at least 32)",
    ]


def test_two_jobs_on_one_key_are_a_problem_named_without_the_key() -> None:
    """kastlan's: the seal key is not the JWT secret."""
    problems = distinct_secrets_problems(
        {
            "KASTLAN_JWT_SECRET": STRONG,
            "KASTLAN_TOTP_SEAL_KEY": SecretStr(STRONG + "  "),
            "KASTLAN_JOBS_TOKEN": None,
            "KASTLAN_EDGE_TOKEN": "",
            "KASTLAN_OTHER": STRONG[::-1],
        }
    )
    assert problems == ["KASTLAN_TOTP_SEAL_KEY is the same as KASTLAN_JWT_SECRET; each must be its own"]
    assert STRONG not in problems[0]
    assert distinct_secrets_problems({"A": STRONG, "B": STRONG[::-1]}) == []


@pytest.mark.parametrize(
    ("url", "environ", "deployed"),
    [
        ("http://localhost:5173", {}, False),
        ("http://192.168.1.20:5173", {}, False),  # a phone on the desk, over the LAN
        ("http://kastlan.test", {}, False),
        ("http://bench-laptop:5175", {}, False),  # a machine's own name (0.34, Kurvenschmiede's)
        ("http://134744072:5175", {}, True),  # a number: 8.8.8.8 to a browser
        ("https://staunlabor.app", {}, True),
        ("", {}, True),  # unreadable: the doubt is a deployment
        ("http://localhost:5173", {"K_SERVICE": "staunlabor-backend"}, True),
        ("http://localhost:5173", {"CLOUD_RUN_JOB": "migrate"}, True),
        ("http://localhost:5173", {"K_SERVICE": ""}, False),
    ],
)
def test_a_deployment_is_a_public_origin_or_cloud_run(url: str, environ: dict[str, str], deployed: bool) -> None:
    assert is_deployed(url, environ=environ) is deployed


@pytest.mark.parametrize(
    ("url", "deployed"),
    [
        # keksdose's own table (tests/unit/test_jwt_secret_gate.py), unchanged
        ("http://localhost:5173", False),
        ("http://127.0.0.1:5174", False),
        ("https://[::1]:4173", False),
        ("https://keksdose.app", True),
        ("https://books.example.com/app", True),
        # where it differs from the default reading
        ("http://0.0.0.0:5173", False),
        ("http://[::]:5173", False),
        ("http://127.0.0.2:5173", False),
        ("http://app.localhost:5173", False),
        ("http://localhost.:5173", False),
        ("http://192.168.1.20:5173", True),  # a server at home: nobody watches it
        ("http://bench-laptop:5175", True),
        ("http://nas.local", True),
        ("http://kastlan.test", True),
        ("", False),  # blank_url="local": set to nothing is a laptop
        ("   ", False),
        ("keksdose.app", True),  # set and unreadable (no scheme): still a deployment
        ("http://[::1", True),
    ],
)
def test_keksdoses_reading_counts_only_this_machine_as_a_laptop(url: str, deployed: bool) -> None:
    """``local_origins="this_machine"`` and ``blank_url="local"`` (0.35): keksdose's
    ``app_base_url_is_remote`` on the kit's function."""
    assert is_deployed(url, environ={}, local_origins="this_machine", blank_url="local") is deployed


def test_each_option_moves_only_its_own_question() -> None:
    assert is_deployed("", environ={}, blank_url="local") is False
    assert is_deployed("", environ={}, local_origins="this_machine") is True  # the doubt, by default
    assert is_deployed("http://192.168.1.20:5173", environ={}, blank_url="local") is False
    # Cloud Run wins over both
    assert is_deployed("", environ={"K_SERVICE": "keksdose"}, local_origins="this_machine", blank_url="local")


def test_an_option_outside_its_values_is_refused_not_read_as_either() -> None:
    with pytest.raises(ValueError, match="local_origins is one of 'private_network', 'this_machine', not 'machine'"):
        is_deployed("http://localhost", local_origins="machine")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="blank_url is one of 'deployed', 'local', not 'laptop'"):
        is_deployed("http://localhost", blank_url="laptop")  # type: ignore[arg-type]


def test_the_process_s_own_environment_is_asked_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)
    assert is_deployed("http://localhost:5173") is False
    monkeypatch.setenv("K_SERVICE", "app")
    assert is_deployed("http://localhost:5173") is True


def test_a_deployment_with_problems_is_refused_with_every_one_of_them() -> None:
    problems = ["X_JWT_SECRET is not set", "X_REGISTRATION_ALLOWLIST is empty"]
    with pytest.raises(StartupRefusedError) as refused:
        check_startup(problems, deployed=True)
    assert refused.value.problems == tuple(problems)
    assert str(refused.value) == (
        "Refusing to start a deployment: X_JWT_SECRET is not set; X_REGISTRATION_ALLOWLIST is empty."
    )
    assert isinstance(refused.value, RuntimeError)  # as the apps raised by hand


def test_a_laptop_with_problems_boots_and_says_each(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.settings"):
        check_startup(["X_JWT_SECRET is not set", "X_TOTP_KEYS is not set"], deployed=False)
    assert [r.getMessage() for r in caplog.records if r.name == "eifi1_server_kit.settings"] == [
        "X_JWT_SECRET is not set. Development only.",
        "X_TOTP_KEYS is not set. Development only.",
    ]
    caplog.clear()
    own = logging.getLogger("demoapp")
    with caplog.at_level(logging.WARNING, logger="demoapp"):
        check_startup(["X_JWT_SECRET is not set"], deployed=False, log=own)
    assert [r.name for r in caplog.records] == ["demoapp"]


def test_no_problem_is_no_word_and_no_refusal(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        check_startup([], deployed=True)
        check_startup([], deployed=False)
    assert caplog.records == []
