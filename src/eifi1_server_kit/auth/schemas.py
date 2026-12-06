"""The wire shapes of sign-up, sign-in and the account (§4.2, §5.1, §6.1).

Lifted from keksdose ``backend/keksdose/domain/schemas/auth.py`` (cited per class), with
the contract's changes: first and last name instead of ``display_name``, a read-only
``display_name`` and ``name_incomplete`` derived from them, and the challenges'
discriminators as ``Literal[True]``. Every class is meant to be SUBCLASSED — the app adds
its fields and narrows a type::

    class RegisterRequest(kit.RegisterRequest):
        reporting_currency: CurrencyCode | None = None  # keksdose's app field

    class UserResponse(kit.UserResponse):
        role: UserRole                                  # the app's vocabulary
        is_demo: bool = False

        def name_completion_exempt(self) -> bool:      # §3.3: a demo is never incomplete
            return self.is_demo

    class PasswordChangeChallenge(kit.PasswordChangeChallenge):
        encrypted: bool = False                         # keksdose's app field (§5.1)

No ``email-validator``: kastlan does not install it, so :data:`Email` checks the shape
(one ``@``, a dotted domain, no spaces) and normalises (§3.1). The verification mail is
what proves an address; an app that wants ``EmailStr``'s stricter check re-declares the
field.

**The app's choices are class variables** (the knobs), each set by the account router from
``AuthDeps`` on the bodies it reads, or by the app in its subclass: ``offered_locales``
(0.30), ``last_name_required`` (0.36: one name may be enough) and, on :class:`ProfileUpdate`,
``feature_levels`` and ``feature_area_ids`` (0.36: keksdose's Simple / Enhanced and its opt-in
areas). An answer's ``last_name_required`` (:class:`UserCore`) the app sets in its own
subclass, and the router checks it. Left alone, each reads as 0.35 did: the same 422s, the same
answers, the same JSON schema.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    StringConstraints,
    ValidatorFunctionWrapHandler,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, PydanticCustomError

from eifi1_server_kit.auth.accounts import full_name, name_incomplete, normalise_email
from eifi1_server_kit.notifications.timing import is_known_zone
from eifi1_server_kit.settings import canonical_locale

#: bcrypt hashes at most 72 BYTES, and bcrypt 5 RAISES past it in both the hash and the
#: check (keksdose ``infrastructure/security.py`` ``BCRYPT_MAX_PASSWORD_BYTES``).
MAX_PASSWORD_BYTES = 72
#: The one hard rule a NEW password has (keksdose feedback #124); any checklist is advisory.
MIN_PASSWORD_LENGTH = 8
#: First and last name, after trimming (§3.1): the old ``display_name`` limit, so a
#: migrated name fits.
MAX_NAME_LENGTH = 120
#: RFC 5321's path limit, less the angle brackets.
MAX_EMAIL_LENGTH = 254
#: A locale tag as the UI sends it — ``de-CH``, ``en``, ``zh-Hans`` (keksdose
#: ``ProfileUpdateRequest.locale``). Not a list of shipped languages: an app narrows it.
LOCALE_PATTERN = r"^[A-Za-z]{2}(-[A-Za-z0-9]{2,4})?$"
#: What a new account is written to in when the form did not say: the UI's German, the
#: kit's fallback language (i18n H7).
DEFAULT_LOCALE = "de-CH"

#: A text size as stored on the account (``docs/text-size-harmonization.md`` §2.1,
#: §10.6): 100, 125 and 150 % of the browser's own font size.
TextSize = Literal["normal", "large", "xlarge"]
#: A contrast mode as stored on the account (text-size §2.4, §10.6). ``"system"`` follows
#: the device's ``prefers-contrast``; it is a stored value, not the absence of one.
ContrastMode = Literal["system", "standard", "more"]
#: The text sizes in the settings card's order (text-size §10.6) — the kit's
#: ``TextSizeSetting`` offers the same three.
TEXT_SIZES: tuple[TextSize, ...] = ("normal", "large", "xlarge")
#: The contrast modes in the settings card's order (text-size §10.6). ``"system"`` is one
#: of them, because the PATCH rule refuses an explicit ``null``: without it, somebody who
#: picked "More" could never go back to following the device.
CONTRAST_MODES: tuple[ContrastMode, ...] = ("system", "standard", "more")


def _normalised(value: object) -> object:
    return normalise_email(value) if isinstance(value, str) else value


def _plausible_email(value: str) -> str:
    """One ``@``, a non-empty local part of at most 64, a dotted domain, no whitespace."""
    local, at, domain = value.partition("@")
    labels = domain.split(".")
    if (
        not at
        or not local
        or len(local) > 64
        or "@" in domain
        or len(labels) < 2
        or not all(labels)
        or any(char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ValueError("Invalid email address")
    return value


#: An address as it comes in: trimmed, lower-cased (a ``+tag`` kept), then checked for
#: shape — every entry normalises (§3.1).
Email = Annotated[
    str,
    BeforeValidator(_normalised),
    Field(max_length=MAX_EMAIL_LENGTH),
    AfterValidator(_plausible_email),
]


def _within_bcrypt_limit(value: str) -> str:
    if len(value.encode()) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password must be at most {MAX_PASSWORD_BYTES} bytes (non-ASCII characters count for more than one)"
        )
    return value


#: A NEW password: 8 characters at least, 72 bytes at most — a clean 422 where a password
#: is SET, because truncating would let two passwords open one account (keksdose
#: ``schemas/auth.py`` ``NewPassword``).
NewPassword = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH), AfterValidator(_within_bcrypt_limit)]
#: An EXISTING password presented for checking: no minimum (the account may predate the
#: rule), the same ceiling — an over-long one could not have been set (keksdose
#: ``ExistingPassword``).
ExistingPassword = Annotated[str, AfterValidator(_within_bcrypt_limit)]
#: A first or last name: 1–120 characters after trimming, any script (§3.1).
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH)]
#: The last name as the bodies declare it (0.36): :data:`PersonName` without its minimum, which
#: the ``last_name_required`` knob adds back (:func:`_given_last_name`) where the app keeps it.
_LastName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_NAME_LENGTH)]
#: A locale tag (:data:`LOCALE_PATTERN`).
LocaleTag = Annotated[str, StringConstraints(strip_whitespace=True, pattern=LOCALE_PATTERN)]


#: The longest IANA name the account's zone columns hold (``String(64)``).
MAX_ZONE_LENGTH = 64


def _known_zone(value: str) -> str:
    if not is_known_zone(value):
        raise ValueError("must be an IANA zone name, such as Europe/Zurich")
    return value


def _known_zone_or_none(value: object) -> object:
    """A device's zone at sign-up: one this server doesn't know is dropped, never a 422 —
    a sign-up must not fail over an observation (the next app start reports again)."""
    return value if value is None or (isinstance(value, str) and is_known_zone(value)) else None


#: An IANA zone ``zoneinfo`` knows (``Europe/Zurich``), at most :data:`MAX_ZONE_LENGTH`
#: characters (notifications §10.3).
ZoneName = Annotated[str, Field(max_length=MAX_ZONE_LENGTH), AfterValidator(_known_zone)]
#: :func:`apply_zone_update`'s fields: pass them as ``apply_patch``'s ``skip``, so a demo's
#: zone is never written.
PROFILE_ZONE_FIELDS: tuple[str, ...] = ("device_timezone",)


def _as_utc(value: datetime) -> datetime:
    """Aware and in UTC: a naive value is read as UTC (SQLite, and kastlan's naive
    columns), an aware one converted."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


#: An instant on the wire, always ISO-8601 in UTC (``2026-10-08T09:00:00Z``): the client
#: counts down to it (landing-demo §5.3), so it must never be a local time without an
#: offset, which a browser would read in ITS zone.
UtcDateTime = Annotated[datetime, AfterValidator(_as_utc)]


class SharedDeviceChoice(BaseModel):
    """The sign-in's "This is a shared computer" (ui-kit's ``SharedComputerChoice``; 0.27).

    On every request that starts a session: :class:`LoginRequest` and :class:`RegisterRequest`
    (Marcel 2026-11-13: registering starts a session as a sign-in does) have it, and an app
    mixes it into its passkey finish (``class PasskeyLoginFinishRequest(SharedDeviceChoice): …``), which
    the kit has no schema for. ``True`` starts a shared session, with the short life of
    :class:`~eifi1_server_kit.auth.SessionPolicy`; a step between the form and the session
    (the 2FA code, a required password change) carries it in its challenge
    (``challenge_claims(…, shared_device=…)``).
    """

    #: Ticked on the sign-in form. ``false`` when left out, so a client from before the box
    #: signs in as before; a boolean, never ``null``.
    shared_device: bool = False


def _given_last_name(value: object, handler: ValidatorFunctionWrapHandler, required: bool) -> object:
    """The last name, trimmed and at most 120 characters, and where the app keeps it required
    (``last_name_required``, 0.36) not empty: the very refusal :data:`PersonName` answered —
    ``string_too_short`` at ``last_name``, its message, its ``min_length`` and the input as it
    was sent — so an app that leaves the knob alone answers its 422s as in 0.35."""
    name = handler(value)
    if required and name == "":
        raise PydanticCustomError(
            "string_too_short", "String should have at least {min_length} character", {"min_length": 1}
        )
    return name


def _last_name_schema(schema: JsonSchemaValue, required: bool) -> None:
    """``minLength`` 1 on the last name's string where the app keeps it required, as
    :data:`PersonName` wrote it: the knob left alone, the schema is 0.35's."""
    if not required:
        return
    field = schema["properties"]["last_name"]
    for branch in field.get("anyOf", (field,)):
        if branch.get("type") == "string":
            branch["minLength"] = 1


def _offered_locale(value: object, offered: Sequence[str] | None) -> object:
    """The locale check every body with an ``offered_locales`` knob shares (settings §6.2; the
    sign-up and the invitation since 0.30): canonical BEFORE the tag's pattern runs, so
    ``de_ch`` is read as ``de-CH`` rather than refused for its underscore, and a language the
    app doesn't offer is one refusal — the field's ``value_error``, a 422 — wherever it is
    sent."""
    if offered is None or not isinstance(value, str):
        return value
    locale = canonical_locale(value, offered)
    if locale is None:
        raise ValueError(f"locale must be one of {', '.join(offered)}")
    return locale


class RegisterRequest(SharedDeviceChoice):
    """``POST /auth/register`` (§4.2; keksdose ``UserCreate``).

    ``{email, password, first_name, last_name, locale, invite_token?}`` plus the app's
    fields in its subclass (kastlan's company, keksdose's currency). Unknown fields are
    refused: a role or a company id sent by a client is a 422, not silently dropped —
    they come from the invitation or the app's default, never from the form (§4.3).
    ``shared_device`` (0.27, :class:`SharedDeviceChoice`): a new account made on a computer
    marked as shared gets the same short session as a sign-in there.

    **One name may be enough** (0.36, keksdose): with ``last_name_required = False`` (set by
    ``AuthDeps.last_name_required``) ``last_name`` may be ``""`` — still sent, as the kit's
    form sends it, still trimmed and at most 120 characters. Left ``True``, an empty one is
    0.35's ``string_too_short``.
    """

    model_config = ConfigDict(extra="forbid")

    #: The app's languages (0.30, ``AuthDeps.offered_locales`` sets it on the router's body);
    #: ``None`` checks the tag's shape only, as before. :class:`ProfileUpdate`'s knob.
    offered_locales: ClassVar[Sequence[str] | None] = None
    #: Whether a person must give a last name (0.36, ``AuthDeps.last_name_required`` sets it
    #: on the router's body). ``False``: ``""`` is one name, given on purpose.
    last_name_required: ClassVar[bool] = True

    email: Email
    password: NewPassword
    first_name: PersonName
    #: Required as a key; ``""`` only where ``last_name_required`` is ``False``.
    last_name: _LastName
    locale: LocaleTag = DEFAULT_LOCALE
    #: ``/register?invite=<token>`` (§4.4); its mail address must accept ``email``
    #: (:func:`~eifi1_server_kit.auth.invitation_accepts`).
    invite_token: str | None = Field(default=None, min_length=1, max_length=256)
    #: The device's zone (``Intl…timeZone``, notifications §10.3, 0.16), stored as the
    #: account's ``device_timezone``; one this server doesn't know is dropped, not refused.
    device_timezone: Annotated[str | None, BeforeValidator(_known_zone_or_none)] = Field(
        default=None, max_length=MAX_ZONE_LENGTH
    )

    @field_validator("locale", mode="before")
    @classmethod
    def _offered_locale(cls, value: object) -> object:
        return _offered_locale(value, cls.offered_locales)

    @field_validator("last_name", mode="wrap")
    @classmethod
    def _given_last_name(cls, value: object, handler: ValidatorFunctionWrapHandler) -> object:
        return _given_last_name(value, handler, cls.last_name_required)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler, /) -> JsonSchemaValue:
        schema = handler(core_schema)
        _last_name_schema(handler.resolve_ref_schema(schema), cls.last_name_required)
        return schema


class LoginRequest(SharedDeviceChoice):
    """``POST /auth/login {email, password, shared_device}`` (§5.1; keksdose ``UserLogin``;
    ``shared_device`` since 0.27, :class:`SharedDeviceChoice`)."""

    email: Email
    password: ExistingPassword


class TokenResponse[UserT = Any](BaseModel):
    """A session (§5.1; keksdose ``TokenResponse``): ``{access_token, refresh_token,
    token_type, user, expires_at}``.

    ``refresh_token`` is ``None`` for a session that cannot be renewed — the demo
    (``docs/landing-demo-harmonization.md`` §5.3), whose access token lives to the demo
    account's end. ``expires_at`` says when the access token ends; the demo MUST send it,
    because the client's countdown and its end page run from it and the client never
    decodes the JWT (§5.3). ``user`` is the app's :class:`UserResponse` subclass —
    ``TokenResponse[MyUserResponse]`` — and ``Any`` unparametrised. An app that boots
    offline reads the user from here, so it carries ``name_incomplete`` too (§3.3).
    """

    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    user: UserT
    #: When the access token ends, ISO-8601 in UTC: set for a demo session
    #: (:func:`~eifi1_server_kit.demo.demo_expires_at`); optional for any other.
    expires_at: UtcDateTime | None = None


class RefreshRequest(BaseModel):
    """``POST /auth/refresh {refresh_token}`` (auth §6.2, §11; keksdose, kastlan and
    Kurvenschmiede ``RefreshRequest``, field for field).

    The token is plain text, with no length rule: an empty or malformed one is the
    route's ``401 {code: "session_ended"}``, never a 422. ui-kit's
    ``attachSessionRefresh`` reads a 422 as a client fault that a sign-out would not mend
    (transient), so a 422 here would leave a device that holds a broken token signed in,
    refreshing at every request. What the route answers is
    :mod:`~eifi1_server_kit.auth.tokens`' "Refreshing a session".
    """

    refresh_token: str


class TwoFactorChallenge(BaseModel):
    """The password was right; the second factor is next (§5.1; keksdose
    ``TwoFactorChallengeResponse``) → ``POST /auth/login/2fa {challenge_token, code}``."""

    requires_2fa: Literal[True] = True
    challenge_token: str


class PasswordChangeChallenge(BaseModel):
    """The sign-in passed; the account must choose a new password before it gets a
    session (§5.1; keksdose ``PasswordChangeChallengeResponse``) →
    ``POST /auth/login/set-password``.

    A DIFFERENT discriminator from :class:`TwoFactorChallenge` on purpose: a client
    narrows the ``/auth/login`` union on the field's name. App fields ride along in a
    subclass — keksdose's ``encrypted`` — and the kit's form passes them through.
    """

    requires_password_change: Literal[True] = True
    challenge_token: str


class UserCore(BaseModel):
    """The account's fields every answer about a person shares (0.32): :class:`UserResponse`
    without its derived names. :class:`UserResponse` adds ``display_name`` and
    ``name_incomplete``; ``user_admin.AdminUserRowBase`` adds ``name_incomplete`` alone, for
    an answer about ANOTHER person, which carries first and last name and no formatted
    ``display_name`` (§3.2, keksdose's rule). Subclass :class:`UserResponse`, not this, for
    ``/auth/me``.
    """

    model_config = ConfigDict(from_attributes=True)

    #: Whether an empty last name makes the name incomplete (0.36): ``False`` for an app that
    #: lets a person give one name, whose ``name_incomplete`` then asks for a first name only.
    #: Set in the app's subclass as ``AuthDeps.last_name_required`` says; the routers check
    #: ``me_model`` and the roster's row against it when built.
    last_name_required: ClassVar[bool] = True

    id: int
    #: As stored — already normalised; not re-validated on the way out.
    email: str
    first_name: str
    #: May be ``""`` on a migrated account until the name is completed (§3.3), and for good
    #: where the app lets a person give one name (``last_name_required``, 0.36).
    last_name: str
    locale: str
    #: The app's role, or ``None`` for an account that holds none (kastlan: in no company).
    #: Required all the same: the key is always in the answer.
    role: str | None
    is_active: bool
    email_verified: bool = False
    totp_enabled: bool = False
    created_at: datetime
    #: When a demo account ends, ISO-8601 in UTC (landing-demo §5.3): ``created_at`` plus
    #: the maximum age, :func:`~eifi1_server_kit.demo.demo_expires_at`. ``None`` for a real
    #: account. The ORM row rarely has it, so the app passes it — a property on its model
    #: read through ``from_attributes``, or ``model_copy(update=…)``.
    demo_expires_at: UtcDateTime | None = None
    #: The account's text size (text-size §6, §10.6); ``None`` = never chosen, so a device
    #: without its own choice uses Normal. The app's column, read through
    #: ``from_attributes``; an app without the column yet answers ``None``.
    text_size: TextSize | None = None
    #: The account's contrast mode (text-size §6, §10.6); ``None`` = never chosen, which
    #: reads as ``"system"``.
    contrast: ContrastMode | None = None
    #: The zone the device last used reported (notifications §10.3, 0.16), an IANA name;
    #: the client reports its own when it differs. It IS the account's zone — automatic
    #: only (amended 2026-10-20), ``None`` = the app's (``effective_zone``).
    device_timezone: str | None = None
    #: The account's feature level (0.36, keksdose's ``simple`` or ``enhanced``): the app's
    #: word, the kit's only the mechanism. ``None`` = never chosen, so the client uses the
    #: app's default for a new account, as with ``text_size``. The app's column
    #: (:class:`~eifi1_server_kit.auth.sql.FeatureColumns`), read through ``from_attributes``;
    #: an app without it answers ``None``.
    feature_level: str | None = None
    #: The areas the account opted into (0.36, keksdose's ``shopping``, ``assets``, ``tax``), in
    #: the app's order; ``[]`` is none, ``None`` never chosen. Read as ``feature_level`` is.
    feature_areas: list[str] | None = None

    def name_completion_exempt(self) -> bool:
        """Override to exempt an account from completing its name — keksdose's demo
        session (``return self.is_demo``, §3.3)."""
        return False


class UserResponse(UserCore):
    """``GET /auth/me`` (§6.1): the core every app answers; subclass to add its own.

    ``display_name`` and ``name_incomplete`` are DERIVED and read-only: computed from
    ``first_name`` / ``last_name`` on every serialisation, never accepted as input. The
    display name is written in the user's own ``locale`` — this is the user reading about
    themselves; the kit formats from first and last name on screen, in the reader's
    language, and uses ``display_name`` only as a fallback (§3.2).

    ``role`` is the app's vocabulary; narrow it to the app's enum in the subclass. Since
    0.21 it may be ``None`` — always answered, ``null`` for an account that holds no role:
    a kastlan user in no company (its ``MeResponse.role``). An app whose every account has
    one narrows it as before (``role: UserRole``, keksdose), and its answer stays a string.
    """

    @computed_field  # type: ignore[prop-decorator]
    @property
    def display_name(self) -> str:
        """The name in the user's language (:func:`~eifi1_server_kit.auth.full_name`)."""
        return full_name(self.first_name, self.last_name, self.locale)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def name_incomplete(self) -> bool:
        """Either part empty — the app shows ``CompleteNameDialog`` after sign-in (§3.3); only
        the first where the app lets a person give one name (``last_name_required``, 0.36)."""
        return name_incomplete(
            self.first_name,
            self.last_name,
            is_demo=self.name_completion_exempt(),
            last_name_required=self.last_name_required,
        )


#: The fields of :class:`ProfileUpdate` that a PATCH may leave out but never null. The
#: text size and the contrast are among them (text-size §10.6): their ``null`` means only
#: "never chosen", which a person cannot choose — "System" is a value of its own. So are the
#: feature level and areas (0.36): ``[]`` is "no area", and "never chosen" is no choice.
PROFILE_NOT_NULLABLE: tuple[str, ...] = (
    "first_name",
    "last_name",
    "locale",
    "text_size",
    "contrast",
    "device_timezone",
    "feature_level",
    "feature_areas",
)


def _in_vocabulary(value: str, vocabulary: Sequence[str] | None) -> str:
    """A feature level the app offers (0.36): a 422 for any other, and for any at all where
    the app offers none (``feature_levels`` ``None``: it has no such column)."""
    if vocabulary is None:
        raise ValueError("this app keeps no feature level")
    if value not in vocabulary:
        raise ValueError(f"feature_level must be one of {', '.join(vocabulary)}")
    return value


def _among_vocabulary(value: list[str], vocabulary: Sequence[str] | None) -> list[str]:
    """Feature areas the app offers, each once (0.36), answered in the app's order so the
    stored list does not depend on the order they were ticked in; a 422 for an unknown or a
    repeated one, and for any list at all where the app offers none."""
    if vocabulary is None:
        raise ValueError("this app keeps no feature areas")
    if any(area not in vocabulary for area in value):
        raise ValueError(f"feature_areas must be among {', '.join(vocabulary)}")
    if len(set(value)) != len(value):
        raise ValueError("feature_areas names each area once")
    return [area for area in vocabulary if area in value]


def _feature_schema(schema: JsonSchemaValue, name: str, vocabulary: Sequence[str] | None) -> None:
    """A feature field in the JSON schema only where the app offers it (0.36), with its
    vocabulary as an ``enum``: without the knob the schema is 0.35's."""
    properties = schema["properties"]
    if vocabulary is None:
        del properties[name]
        return
    for branch in properties[name]["anyOf"]:
        if branch.get("type") == "string":
            branch["enum"] = list(vocabulary)
        elif branch.get("type") == "array":
            branch["items"] = {"enum": list(vocabulary), "type": "string"}
            branch["uniqueItems"] = True


class ProfileUpdate(BaseModel):
    """``PATCH /auth/me {first_name?, last_name?, locale?, text_size?, contrast?,
    device_timezone?, feature_level?, feature_areas?}`` (§6.1;
    Kurvenschmiede ``ProfileUpdate``; ``docs/text-size-harmonization.md`` §6, §10.6).

    Every field optional, so the language picker writes the locale alone, and the text-size
    and contrast cards write theirs alone (a pick writes the device and the account). Unknown fields
    are refused (``extra="forbid"``): the obvious next field somebody sends is ``role``
    or ``email``, and a schema that silently ignored it would read as having accepted it.
    An explicit ``null`` is refused too — a name cannot be cleared, and
    ``model_dump(exclude_unset=True)`` would otherwise carry it onto a NOT NULL column.
    Write it with :func:`~eifi1_server_kit.settings.apply_patch` and
    :data:`PROFILE_NOT_NULLABLE` (settings §6.1).

    **The locale, from the app's languages** (settings §6.2): set :attr:`offered_locales`
    in a subclass — or build the class with
    :func:`~eifi1_server_kit.settings.profile_update_model` — and the locale goes through
    :func:`~eifi1_server_kit.settings.canonical_locale`: ``de_ch`` is stored as ``de-CH``,
    ``de`` as the offered German, and a language the app doesn't offer is a 422. Unset,
    only the tag's shape is checked, as before.

    **The zone** (notifications §10.3, 0.16; amended 2026-10-20, Marcel: automatic only):
    ``device_timezone``, the device's report (never ``null``), an IANA name ``zoneinfo``
    knows; one it doesn't know (a browser's tzdata newer than the server's), or any value
    that isn't a name, is **dropped** — left unset, never written — as
    :class:`RegisterRequest` drops it (0.17.0; ``null`` stays a 422). There is no pick: a ``timezone`` field — only a stale ≤0.45 bundle's
    picker still sends one — is **a 422 from 0.18** as any unknown field is (ignored in 0.16
    and 0.17). A demo's zone is ignored, as
    its locale and appearance are in Kurvenschmiede::

        apply_patch(user, body, not_nullable=PROFILE_NOT_NULLABLE, skip=PROFILE_ZONE_FIELDS)
        apply_zone_update(user, body, is_demo=user.is_demo)

    **One name may be enough** (0.36, keksdose): with ``last_name_required = False``
    (``AuthDeps.last_name_required``) ``last_name`` may be ``""``, which clears it; left
    ``True``, ``""`` is 0.35's ``string_too_short``.

    **The feature level and areas** (0.36, keksdose's Simple / Enhanced and its opt-in areas):
    the vocabulary is the app's, set as :attr:`feature_levels` and :attr:`feature_area_ids`
    (``AuthDeps.feature_levels`` and ``feature_areas`` set them on the router's body).
    ``feature_level`` is one of the levels, ``feature_areas`` a list of the areas, each once,
    stored in the app's order (``[]`` opts out of every area); anything else is a 422, as is
    ``null``. While a knob is ``None`` the app keeps no such column: sending the field at all
    is a 422, and the JSON schema leaves it out, as 0.35's did.
    """

    model_config = ConfigDict(extra="forbid")

    #: The app's languages in its menu's order (``("de-CH", "en", "fr", "it")``); ``None``
    #: checks the tag's shape only (:data:`LOCALE_PATTERN`).
    offered_locales: ClassVar[Sequence[str] | None] = None
    #: Whether a person must give a last name (0.36, :class:`RegisterRequest`'s knob).
    last_name_required: ClassVar[bool] = True
    #: The app's feature levels (0.36, keksdose's ``("simple", "enhanced")``); ``None``: the
    #: app has none, and ``feature_level`` is refused.
    feature_levels: ClassVar[Sequence[str] | None] = None
    #: The app's opt-in areas (0.36, keksdose's ``("shopping", "assets", "tax")``), in its
    #: order; ``None``: the app has none, and ``feature_areas`` is refused.
    feature_area_ids: ClassVar[Sequence[str] | None] = None

    first_name: PersonName | None = None
    #: ``""`` clears it where ``last_name_required`` is ``False``.
    last_name: _LastName | None = None
    locale: LocaleTag | None = None
    #: One of :data:`TEXT_SIZES`; left out keeps the account's, ``null`` is refused.
    text_size: TextSize | None = None
    #: One of :data:`CONTRAST_MODES`; left out keeps the account's, ``null`` is refused.
    contrast: ContrastMode | None = None
    #: The device's zone, reported at app start when it differs from the stored one; a
    #: report, so ``null`` is refused, and one this server doesn't know is dropped (left
    #: unset, 0.17.0). Write it with :func:`apply_zone_update`, which ignores a demo's.
    device_timezone: ZoneName | None = None
    #: One of :attr:`feature_levels`; left out keeps the account's, ``null`` is refused.
    feature_level: str | None = None
    #: Some of :attr:`feature_area_ids`, each once; left out keeps the account's, ``null`` is
    #: refused.
    feature_areas: list[str] | None = None

    @field_validator("locale", mode="before")
    @classmethod
    def _offered_locale(cls, value: object) -> object:
        """Canonical BEFORE the pattern runs, so ``de_ch`` is read as ``de-CH`` rather than
        refused for its underscore."""
        return _offered_locale(value, cls.offered_locales)

    @field_validator("last_name", mode="wrap")
    @classmethod
    def _given_last_name(cls, value: object, handler: ValidatorFunctionWrapHandler) -> object:
        return _given_last_name(value, handler, cls.last_name_required)

    @field_validator("feature_level")
    @classmethod
    def _offered_level(cls, value: str) -> str:
        return _in_vocabulary(value, cls.feature_levels)

    @field_validator("feature_areas")
    @classmethod
    def _offered_areas(cls, value: list[str]) -> list[str]:
        return _among_vocabulary(value, cls.feature_area_ids)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler, /) -> JsonSchemaValue:
        schema = handler(core_schema)
        resolved = handler.resolve_ref_schema(schema)
        _last_name_schema(resolved, cls.last_name_required)
        _feature_schema(resolved, "feature_level", cls.feature_levels)
        _feature_schema(resolved, "feature_areas", cls.feature_area_ids)
        return schema

    @model_validator(mode="before")
    @classmethod
    def _refuse_explicit_nulls(cls, data: object) -> object:
        if isinstance(data, dict):
            for name in PROFILE_NOT_NULLABLE:
                if name in data and data[name] is None:
                    raise ValueError(f"{name} cannot be null; leave it out to keep it")
            if "device_timezone" in data and _known_zone_or_none(data["device_timezone"]) is None:
                # A zone this server doesn't know: dropped as at sign-up, so a report from a
                # browser with newer tzdata doesn't fail on every start (0.17.0).
                data = {key: value for key, value in data.items() if key != "device_timezone"}
        return data


def apply_zone_update(
    user: object | MutableMapping[str, object], patch: BaseModel, *, is_demo: bool
) -> dict[str, object]:
    """Write the zone field the PATCH sent (:data:`PROFILE_ZONE_FIELDS`: the device's
    report) onto ``user`` — an ORM row (``setattr``) or a mutable mapping — and answer it;
    nothing for a demo, whose device zone is never stored (notifications §10.3 Settled).
    ``patch`` is a :class:`ProfileUpdate` (or any model with the field); left out keeps."""
    if is_demo:
        return {}
    written: dict[str, object] = {}
    for name in PROFILE_ZONE_FIELDS:
        if name in patch.model_fields_set:
            value = getattr(patch, name)
            if isinstance(user, MutableMapping):
                user[name] = value
            else:
                setattr(user, name, value)
            written[name] = value
    return written


# --- the account layer's wire shapes (0.29, §12) ------------------------------------------
#
# The requests and answers of ``auth.router``'s routes that layer 1 had no shape for. The
# names are keksdose's where it had one (the reference, §12 "where the contract is silent"),
# and every class may be subclassed like the ones above: ``AuthDeps`` takes the app's
# subclass of each body it reads and each answer an app extends.

#: A one-time token as it arrives in a body: a link's, an invitation's. Bounded, no shape
#: rule: an unknown token is the route's coded refusal, never a 422.
_Token = Annotated[str, Field(min_length=1, max_length=256)]
#: A signed challenge token (a JWT): longer than a one-time token.
_ChallengeToken = Annotated[str, Field(min_length=1, max_length=4096)]


class SetPasswordRequest(BaseModel):
    """``POST /auth/login/set-password {challenge_token, new_password}`` (§5.1; keksdose
    ``ForcedPasswordSetRequest``): the new password an admin required, set from the sign-in's
    challenge. No current password: the sign-in that minted the challenge proved who this
    is, by password or by passkey."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: _ChallengeToken
    new_password: NewPassword


#: A second factor's code as typed: six digits from the authenticator (with room for
#: "123 456"), or a backup code (0.32: ``ABCD-EFGH-JKLM-NPQR``, spaces or dashes as typed). The
#: kit tells them apart by shape; anything that is neither is the route's ``two_factor_invalid``,
#: not a 422.
TwoFactorCodeText = Annotated[str, Field(min_length=6, max_length=32)]


class TwoFactorLogin(BaseModel):
    """``POST /auth/login/2fa {challenge_token, code}`` (§5.1, 0.32; keksdose
    ``TwoFactorVerifyRequest``, whose field was ``totp_code``): the sign-in's second step."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: _ChallengeToken
    code: TwoFactorCodeText


class TwoFactorSetupRequest(BaseModel):
    """``POST /auth/me/2fa/setup {password}`` (0.32; keksdose ``TwoFactorSetupRequest``): the
    account's password on EVERY setup, a first one as much as a replacement. A bearer token
    alone must not change how the account signs in: a factor added from a stolen session
    pairs the thief's authenticator, and the owner's next sign-in asks a code they do not have
    (keksdose's AU-3). The password is also the way back from a lost authenticator: a new
    setup replaces the secret without the old one's code."""

    model_config = ConfigDict(extra="forbid")

    password: ExistingPassword


class TwoFactorSetup(BaseModel):
    """The setup's answer: the new secret (base32, for typing in) and its ``otpauth://`` URI,
    which the page draws as a QR code (ui-kit's own encoder; keksdose's ``qr_svg`` is the
    kit's front's). PENDING until a code from it confirms it: what signs in now keeps doing so."""

    secret: str
    otpauth_url: str


class TwoFactorConfirm(BaseModel):
    """``POST /auth/me/2fa/enable {code}`` (0.32; keksdose ``TwoFactorEnableRequest``): a code
    from the pending secret makes it the factor that signs in."""

    model_config = ConfigDict(extra="forbid")

    code: TwoFactorCodeText


class TwoFactorEnabled(BaseModel):
    """Two-factor sign-in is on (0.32): the backup codes, shown once — the server keeps their
    digests only. ``POST /auth/me/2fa/enable`` and ``POST /auth/me/2fa/backup-codes`` answer it."""

    backup_codes: list[str]


class TwoFactorStatus(BaseModel):
    """``GET /auth/me/2fa`` (0.32): whether two-factor sign-in is on, and how many backup codes
    are left (``0`` while it is off)."""

    enabled: bool
    backup_codes_left: int


class TwoFactorBackupCodesRequest(BaseModel):
    """``POST /auth/me/2fa/backup-codes {password}`` (0.32): a new set, the old one gone."""

    model_config = ConfigDict(extra="forbid")

    password: ExistingPassword


class TwoFactorDisableRequest(BaseModel):
    """``POST /auth/me/2fa/disable {password, code}`` (0.32; keksdose's): the password and a
    live code. A secret this server cannot open is switched off by the password alone."""

    model_config = ConfigDict(extra="forbid")

    password: ExistingPassword
    code: TwoFactorCodeText


class PasswordChangeRequest(BaseModel):
    """``POST /auth/me/password {current_password, new_password}`` (§6.3; keksdose
    ``SignInPasswordChangeRequest``, which adds its key wrap in a subclass)."""

    model_config = ConfigDict(extra="forbid")

    current_password: ExistingPassword
    new_password: NewPassword


class TokenRequest(BaseModel):
    """``{token}``: the body of ``/verify-email``, ``/password-reset/check`` and
    ``/invitations/check`` and ``/accept`` (keksdose ``EmailVerifyRequest``,
    ``InvitationTokenRequest``)."""

    model_config = ConfigDict(extra="forbid")

    token: _Token


class PasswordResetRequest(BaseModel):
    """``POST /auth/password-reset/request {email}``: always ``204`` (§4.5)."""

    model_config = ConfigDict(extra="forbid")

    email: Email


class PasswordResetConfirm(TokenRequest):
    """``POST /auth/password-reset/confirm {token, new_password}``: no tokens in the answer
    (§6.3: a reset is not a sign-in)."""

    new_password: NewPassword


class PasswordResetState(BaseModel):
    """The answer of ``/password-reset/check`` and ``/confirm``: which account the link
    resets, told to whoever holds the link (who holds the inbox). An app's fields ride in a
    subclass (keksdose's ``encrypted``, its revoked API tokens) through ``reset_extras``."""

    email: str


class EmailVerificationStatus(BaseModel):
    """``/verify-email`` and ``/resend-verification`` (keksdose's shape): which address, and
    whether it is verified."""

    email: str
    email_verified: bool


class EmailChangeState(BaseModel):
    """``GET /auth/me/email`` and the answers of the request and its re-send (user-admin §6.2;
    keksdose ``EmailChangeState``, with Kurvenschmiede's ``pending_expires_at``): the address
    now, the change it waits on, and whether this answer's mail went out (``None`` on the
    GET, which sent none)."""

    email: str
    pending_email: str | None = None
    pending_expires_at: UtcDateTime | None = None
    sent: bool | None = None


class EmailChangeConfirmed(BaseModel):
    """``POST /auth/me/email/confirm`` (user-admin §6.2): the new address, verified, and how
    many open invitations for it were attached (§12.5 item 9)."""

    email: str
    email_verified: Literal[True] = True
    invitations_attached: int = 0


class InvitationCheck(BaseModel):
    """``POST /auth/invitations/check {token}`` (§4.4): what an invitation is for, without
    spending it. ``email`` fixes the sign-up's address (the kit's ``invitedEmail``);
    ``account_exists`` sends the page to sign-in and accept instead (Kurvenschmiede). The
    app's scope words (a team's name) ride in a subclass through ``describe_invitation``."""

    email: str
    expires_at: UtcDateTime
    account_exists: bool
    role: str | None = None


class InvitationGroup(BaseModel):
    """The group an accepted invitation joined (0.32), as ``AuthHooks.invitation_group``
    names it: a team, a company, a budget."""

    id: int | None = None
    name: str | None = None


class InvitationAccepted(BaseModel):
    """``POST /auth/invitations/accept {token}``: the invitation an existing account took up
    (§4.4). What it attached is the app's (``on_invitation_redeemed``), and the words for it
    ride in a subclass through ``describe_invitation`` (Kurvenschmiede's team name, keksdose's
    budget). ``group`` (0.32): what ``invitation_group`` names, so a page says what the account
    joined; ``None`` without the hook or a group."""

    email: str
    role: str | None = None
    group: InvitationGroup | None = None


class SessionInfo(BaseModel):
    """One row of ``GET /auth/sessions`` (§6.3, user-admin §6.3): a signed-in device, the
    caller's own marked ``current`` (§12.5 item 1). ``id`` is the session's ``sid``, which
    ``DELETE /auth/sessions/{id}`` ends."""

    id: str
    device: str | None = None
    ip_address: str | None = None
    started_at: UtcDateTime
    last_active: UtcDateTime
    expires_at: UtcDateTime
    shared_device: bool = False
    current: bool = False


class DeletionTerms(BaseModel):
    """``GET /auth/me/deletion`` (user-admin §6.4; Kurvenschmiede ``DeletionTerms``): what a
    deletion would do, said before it is asked for. ``days`` is ``None`` in ``operator``
    mode, which promises no date. The app's counts ride in a subclass through
    ``deletion_terms`` (Kurvenschmiede's ``hand_over_count``)."""

    mode: Literal["after_days", "operator"]
    days: int | None = None


class DeletionResult(BaseModel):
    """``POST /auth/me/deletion`` answers ``202`` (keksdose ``AccountDeletionResponse``): when
    the erasure runs (``None`` in ``operator`` mode) and whether the confirming mail went out.
    The app's outcomes (keksdose's revoked tokens, the guests told) ride in a subclass
    through ``on_deletion_requested``."""

    deletion_scheduled_at: UtcDateTime | None = None
    mail_sent: bool


# --- passkeys (0.29, §12.5 item 8) --------------------------------------------------------

#: What the browser hands back from ``navigator.credentials``, serialised by
#: ``@simplewebauthn/browser``: passed to py_webauthn as it is, which parses and refuses it
#: far more precisely than a schema could (Kurvenschmiede ``WebAuthnCredentialJson``).
WebAuthnCredentialJson = dict[str, Any]
#: A passkey's name, as the account page shows it.
MAX_PASSKEY_NAME_LENGTH = 120


class PasskeyOptions(BaseModel):
    """A ceremony's first half: the options for ``navigator.credentials``, and the signed
    challenge token the second half brings back."""

    options: dict[str, Any]
    challenge_token: str


class PasskeyRegistrationBegin(BaseModel):
    """``POST /auth/passkey/register/begin {current_password}`` (Kurvenschmiede): a passkey
    outlives a password change, a reset and every sign-out, so a session alone (a bench PC
    left open) must not be enough to add one."""

    model_config = ConfigDict(extra="forbid")

    current_password: ExistingPassword


class PasskeyRegistrationFinish(BaseModel):
    """``POST /auth/passkey/register/finish {challenge_token, credential, name}``. A blank
    name becomes ``"Passkey"``."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: _ChallengeToken
    credential: WebAuthnCredentialJson
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_PASSKEY_NAME_LENGTH)] = ""


class PasskeyLoginFinish(SharedDeviceChoice):
    """``POST /auth/passkey/login/finish {challenge_token, credential, shared_device}``: the
    usernameless sign-in's second half; ``shared_device`` as the password sign-in's (§5.1)."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: _ChallengeToken
    credential: WebAuthnCredentialJson


class PasskeyRename(BaseModel):
    """``PATCH /auth/passkeys/{id} {name}``."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_PASSKEY_NAME_LENGTH)]


class PasskeyResponse(BaseModel):
    """One passkey as the account page lists it: no credential id and no key (user-admin
    §6.5: a passkey leaves as its name, created and last used)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_at: UtcDateTime
    last_used_at: UtcDateTime | None = None
