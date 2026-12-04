"""Settings on the server: one rule for every settings body, the account's language, and the
app's secrets at start.

``docs/settings-harmonization.md`` §6 in ``Eifi1/ui-kit``. Two things every app's settings
endpoints share; the endpoints themselves, their models and their columns stay in the app.

**One PATCH rule** (§6.1). Every settings write body — ``PATCH /auth/me``, kastlan's
``PATCH /company/settings``, keksdose's ``PUT /push/settings`` and ``/push/preferences`` —
follows the same five rules, whatever its verb: the rule is about the BODY, so keksdose's
push writes stay PUT and still follow it.

1. an omitted field keeps its value;
2. an explicit ``null`` clears a nullable field — back to "not set", or to the field's
   default;
3. an explicit ``null`` on a field that can't be empty is a 422, never a silent skip;
4. unknown fields are a 422 (``extra="forbid"``), so a typo is not a silent no-op;
5. the answer is the whole resource after the change, so the client replaces its copy
   instead of merging.

:func:`apply_patch` is rules 1–3 over a Pydantic model's ``model_fields_set`` — the one
place that tells "left out" from "sent as null" — and refuses a model that would break
rule 4. Rule 5 is the endpoint's ``response_model``. The three apps each had their own
reading of ``null`` before (keksdose's push preferences dropped it, its push settings
kept the old cadence, kastlan skipped it on a required field, Kurvenschmiede refused it),
which is why it is code now and not a convention.

**The account's language** (§6.2). The account holds ONE ``locale``, canonical, from the
app's offered languages: :func:`canonical_locale` replaces keksdose's
``canonical_locale``, kastlan's ``normalize_lang`` and Kurvenschmiede's ``LanguageIn``.
:func:`parse_accept_language` reads a browser's header for a mail to someone without an
account; for everyone with one, mails and pushes use the account's locale and the server
never guesses from the request. ``ProfileUpdate`` takes the app's offered languages through
its ``offered_locales`` knob, or :func:`profile_update_model` builds that class in one call.

**The app's secrets at start** (0.21, the kastlan reuse audit's proposal 11). Each app
checks its signing secret and its keys when it starts and refuses to start in production
on a weak one: :func:`secret_problems` is that check — not set, a placeholder (keksdose's
``change[-_]?me`` rule, :data:`PLACEHOLDER_SECRET`), too short (:data:`MIN_SECRET_LENGTH`).
What follows from a problem — fatal in production, a warning on a laptop — stays the app's.

**The startup gate** (0.33, round A of the kit inventory A5). Every app then wrapped that list
by hand in the same three steps — Kurvenschmiede ``main.verify_deployment``, Staunlabor
``main.check_deployment``, kastlan ``config.validate_security``, keksdose ``main.lifespan``:
collect the problems, refuse to start a deployment on any of them, and only warn on a laptop.
:func:`check_startup` is those steps, :func:`is_deployed` the "is this a deployment" every
one of them asked (Staunlabor's rule: served from an origin the internet can reach, or run by
Cloud Run — both signals fail towards "deployed"), and :func:`distinct_secrets_problems`
kastlan's "the seal key is not the JWT secret". Which checks an app runs stays its own: the
rules differ per app, and the kit's checks are pieces of the list (:func:`secret_problems`,
``auth.passkeys.rp_id_fits``), not a rule set.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import types
from collections.abc import Collection, Iterable, Mapping, MutableMapping, Sequence
from typing import TYPE_CHECKING, Literal, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr

from eifi1_server_kit.dev_switch import origin_is_local

if TYPE_CHECKING:
    from eifi1_server_kit.auth.schemas import ProfileUpdate

__all__ = [
    "CLOUD_RUN_VARIABLES",
    "MIN_SECRET_LENGTH",
    "PATCH_NULL_CODE",
    "PLACEHOLDER_SECRET",
    "BlankUrl",
    "LocalOrigins",
    "PatchNullError",
    "StartupRefusedError",
    "apply_patch",
    "canonical_locale",
    "check_startup",
    "distinct_secrets_problems",
    "is_deployed",
    "parse_accept_language",
    "profile_update_model",
    "secret_problems",
]

logger = logging.getLogger("eifi1_server_kit.settings")

#: The ``code`` of :class:`PatchNullError`, named after ``apply_patch``'s ``not_nullable``.
PATCH_NULL_CODE = "not_nullable"

#: A language tag after case and ``_`` are normalised: a 2–3 letter language, then subtags
#: of 1–8 letters or digits (BCP 47's shape — ``de-ch``, ``zh-hans``, ``es-419``, and
#: Kurvenschmiede's retired ``de-ch-informal``). Anything else is no tag at all.
_TAG = re.compile(r"^[a-z]{2,3}(-[a-z0-9]{1,8})*$")


class PatchNullError(ValueError):
    """An explicit ``null`` on a field that can't be empty (§6.1 rule 3) → ``422``.

    ``{"detail": "first_name cannot be null; leave it out to keep it", "code":
    "not_nullable", "fields": ["first_name"]}`` through
    :func:`~eifi1_server_kit.errors.install_contract_error_handlers`. Every refused field is
    named, in the model's order. A ``ValueError`` like every kit refusal, so an app-wide
    ``ValueError`` → 400 handler cannot swallow its status.
    """

    status_code: int = 422
    code: str = PATCH_NULL_CODE
    extra: Mapping[str, object]

    def __init__(self, fields: Sequence[str]) -> None:
        self.fields = tuple(fields)
        self.extra = {"fields": list(self.fields)}
        names = ", ".join(self.fields)
        if len(self.fields) == 1:
            detail = f"{names} cannot be null; leave it out to keep it"
        else:
            detail = f"{names} cannot be null; leave them out to keep them"
        super().__init__(detail)


def apply_patch(
    obj: object | None,
    update: BaseModel,
    *,
    not_nullable: Iterable[str],
    defaults: Mapping[str, object] | None = None,
    skip: Iterable[str] = (),
) -> dict[str, object]:
    """Write a settings body onto ``obj`` under §6.1's rules 1–3; the fields written.

    For a PATCH and a PUT body alike — the rule is about the body, not the verb::

        changes = apply_patch(user, payload, not_nullable=PROFILE_NOT_NULLABLE)

    * **Only the fields the client sent** are written (``update.model_fields_set``):
      a field left out keeps its value (rule 1), even where the model's default is
      ``None``. That is the whole difference from ``model_dump()``, which cannot tell "left
      out" from "sent as null".
    * **A null clears** (rule 2): it is written as ``None`` — or as ``defaults[name]``,
      for a field whose "not set" is a value (keksdose's push preferences: ``null`` resets
      a type to its default).
    * **A null on a ``not_nullable`` field** is a :class:`PatchNullError` (rule 3, 422),
      raised before ANYTHING is written, so a refused body never leaves ``obj`` half
      changed. ``not_nullable`` is required on purpose: an empty one says "every field may
      be cleared" out loud, and a forgotten one would otherwise reach the database as a
      ``NOT NULL`` violation — a 500.
    * **A ``skip`` field is the caller's to write**: rule 3 still checks it — a null on it
      is refused with the others, before anything is written — but it is neither written
      nor answered. That is how a field with rules of its own reaches its own code:
      notifications' ``types`` goes through
      :func:`~eifi1_server_kit.notifications.apply_switches_patch`
      (``skip=SETTINGS_SKIP``).

    ``obj`` is an ORM row or any object (``setattr``), or a mutable mapping (item
    assignment). Values are written as validated: a nested model stays a model, so dump it
    first for a JSON column. Answers ``{name: value}`` for every field written, in the
    model's order — for the app's audit or its "did the locale change" check.

    **``obj=None`` when every field is skipped**: a body whose fields all have their own
    code (notifications' settings in an app with no push and no digest: ``types`` alone)
    has nothing to write onto. Rule 3 is still checked; nothing is written, and the answer
    is ``{}``::

        apply_patch(None, body, not_nullable=SETTINGS_SKIP, skip=SETTINGS_SKIP)

    Programming errors, raised as :class:`TypeError` / :class:`ValueError` so a test meets
    them on the first call: a model that doesn't forbid unknown fields (rule 4 — without
    ``extra="forbid"`` a typo would be a silent no-op), and a ``not_nullable``, ``defaults``
    or ``skip`` name that is no field of the model (a typo there would switch the guard off
    without a word), or one name in both ``not_nullable`` and ``defaults``, or in both
    ``skip`` and ``defaults`` (a skipped field is not written, so it has no default here),
    or ``obj=None`` with a field that is not skipped (a :class:`TypeError` whatever the
    body sent: a write onto nothing would be lost).
    """
    model = type(update)
    if model.model_config.get("extra") != "forbid":
        raise TypeError(f"{model.__name__} must refuse unknown fields: model_config = ConfigDict(extra='forbid')")
    fields = model.model_fields
    refused_null = frozenset(not_nullable)
    resets = dict(defaults or {})
    skipped = frozenset(skip)
    if unknown := sorted((refused_null | resets.keys() | skipped) - fields.keys()):
        raise ValueError(f"no such field on {model.__name__}: {', '.join(unknown)}")
    if both := sorted(refused_null & resets.keys()):
        raise ValueError(f"a field is either not nullable or reset to a default, not both: {', '.join(both)}")
    if both := sorted(skipped & resets.keys()):
        raise ValueError(f"a skipped field is the caller's to write, so it has no default: {', '.join(both)}")
    if obj is None and (unskipped := [name for name in fields if name not in skipped]):
        raise TypeError(
            f"apply_patch(None, …) writes nothing, so every field of {model.__name__} is skipped; "
            f"not skipped: {', '.join(unskipped)}"
        )

    sent = [name for name in fields if name in update.model_fields_set]
    if nulls := [name for name in sent if name in refused_null and getattr(update, name) is None]:
        raise PatchNullError(nulls)

    written: dict[str, object] = {}
    for name in sent:
        if name in skipped:
            continue
        value = getattr(update, name)
        if value is None and name in resets:
            value = resets[name]
        if isinstance(obj, MutableMapping):
            obj[name] = value
        else:
            setattr(obj, name, value)
        written[name] = value
    return written


def _offered_index(offered: Sequence[str]) -> dict[str, str]:
    """``{normalised tag: the tag as the app writes it}``, in the app's order."""
    if isinstance(offered, str):
        raise TypeError("offered is a sequence of tags, not one tag: ('de-CH', 'en', …)")
    index: dict[str, str] = {}
    for tag in offered:
        index.setdefault(tag.strip().replace("_", "-").lower(), tag)
    if not index:
        raise ValueError("an app offers at least one locale")
    return index


def canonical_locale(tag: str | None, offered: Sequence[str]) -> str | None:
    """The app's own spelling of ``tag`` from ``offered``, or ``None`` (§6.2).

    * **Case and ``_`` normalised**: ``de_ch`` and ``DE-ch`` are ``de-CH``, ``EN`` is
      ``en``; the answer is the offered tag exactly as the app writes it, because every
      client compares the stored string to its own language code.
    * **An offered tag matches exactly**; otherwise **the language's offered tag**: ``de``,
      ``de-DE`` and Kurvenschmiede's retired ``de-informal`` are all the offered ``de-CH``
      (there is one German), ``fr-CH`` is ``fr``. With two offered tags of one language,
      the first in ``offered`` wins.
    * **Anything else is** ``None``: a language the app does not offer, an empty value, or
      a string that is no language tag at all. ``PATCH /auth/me`` answers it with a 422
      (``ProfileUpdate.offered_locales``); a reader of a stored value falls back to the
      app's default.

    ``offered`` is the app's languages in its menu's order — kastlan's ``UI_LANGUAGES``,
    Kurvenschmiede's seven codes. Lifted from keksdose ``domain/server_text.py``
    (``canonical_locale``), kastlan ``domain/i18n.py`` (``normalize_lang``) and
    Kurvenschmiede ``domain/languages.py`` (``LanguageIn``), which each did half of this.
    """
    index = _offered_index(offered)
    requested = (tag or "").strip().replace("_", "-").lower()
    if not _TAG.match(requested):
        return None
    if requested in index:
        return index[requested]
    language = requested.split("-", 1)[0]
    for normalised, written in index.items():
        if normalised.split("-", 1)[0] == language:
            return written
    return None


def _quality(params: str) -> float | None:
    """The ``q`` of one ``Accept-Language`` entry: ``1.0`` when absent, ``None`` when it is
    not a number from 0 to 1 (a malformed entry is skipped, not trusted)."""
    for param in params.split(";"):
        key, _, value = param.partition("=")
        if key.strip().lower() == "q":
            try:
                quality = float(value.strip())
            except ValueError:
                return None
            # NaN fails both comparisons, so it is refused here too.
            return quality if 0.0 <= quality <= 1.0 else None
    return 1.0


def parse_accept_language(header: str | None, offered: Sequence[str]) -> str | None:
    """The best offered locale in an ``Accept-Language`` header, by q-value; else ``None``.

    For a mail to somebody WITHOUT an account — an invitation, a reset for an unknown
    address answered the same way (§6.2). Somebody with an account gets the account's
    locale: the server never guesses from the request then.

    Every entry is read through :func:`canonical_locale`, so ``de-DE`` finds the offered
    ``de-CH``. The highest ``q`` wins and, at equal ``q``, the earlier entry (kastlan
    ``parse_accept_language``); ``q=0`` means "not this one", and an entry with a malformed
    ``q`` or the wildcard ``*`` is skipped — ``None`` then lets the caller use its default.
    """
    if not header:
        return None
    _offered_index(offered)  # the same programming errors as canonical_locale, even for a header of only "*"
    ranked: list[tuple[float, int, str]] = []
    for position, entry in enumerate(header.split(",")):
        tag, _, params = entry.partition(";")
        quality = _quality(params)
        if quality is None or quality <= 0.0:
            continue
        locale = canonical_locale(tag, offered)
        if locale is not None:
            ranked.append((-quality, position, locale))
    return min(ranked)[2] if ranked else None


def profile_update_model(offered: Sequence[str], *, name: str = "ProfileUpdate") -> type[ProfileUpdate]:
    """``ProfileUpdate`` for the app's languages, in one call (settings §7.2)::

        ProfileUpdate = profile_update_model(("de-CH", "en", "fr", "it"))

    A subclass of :class:`~eifi1_server_kit.auth.ProfileUpdate` with ``offered_locales``
    set: everything it already did stays (unknown fields and nulls refused, names trimmed),
    and the locale goes through :func:`canonical_locale` — ``de_ch`` is stored as ``de-CH``,
    and a language the app doesn't offer is a 422. Kurvenschmiede's ``LanguageIn`` override
    and kastlan's own check go.

    **An app that adds fields subclasses instead** and sets the knob — mypy takes no
    function's result as a base class::

        class ProfileUpdate(kit.ProfileUpdate):
            offered_locales = LANGUAGES
            reporting_currency: CurrencyCode | None = None
    """
    # Imported here: auth.schemas imports canonical_locale from this module.
    from eifi1_server_kit.auth.schemas import ProfileUpdate

    locales = tuple(_offered_index(offered).values())
    namespace = {
        "__module__": __name__,
        "__qualname__": name,
        "__doc__": f"``PATCH /auth/me`` for the locales {', '.join(locales)} (:func:`profile_update_model`).",
        "offered_locales": locales,
    }
    # new_class, not type(): the class goes through Pydantic's metaclass like a written one.
    return cast(
        "type[ProfileUpdate]", types.new_class(name, (ProfileUpdate,), exec_body=lambda ns: ns.update(namespace))
    )


# --- the app's secrets at start --------------------------------------------------------------

#: The shortest secret accepted: 32 characters (kastlan ``config.py:194``, its JWT secret and
#: its TOTP seal key), 256 bits of hex or more of base64.
MIN_SECRET_LENGTH = 32

#: An env template's "replace me" value, anywhere in it and without case (keksdose
#: ``infrastructure/settings.py:30-43``): ``CHANGE_ME_…`` in its ``deploy/.env.prod.example``,
#: ``change-me-…`` in its ``backend/.env.example`` and in kastlan's ``.env.example``,
#: ``changeme``. Searched, not matched at the start as keksdose's prefix is, so the code
#: defaults that END with it (keksdose's ``dev-secret-change-me``) need no list of their own.
#: A pattern rather than a list, so a template line added later is caught without anyone
#: keeping a set in step; a random secret holds it by chance about never.
PLACEHOLDER_SECRET = re.compile(r"change[-_]?me", re.IGNORECASE)


def _plain(value: str | SecretStr | None) -> str:
    """A secret's text, for a check that never prints it."""
    return value.get_secret_value() if isinstance(value, SecretStr) else value or ""


def secret_problems(
    value: str | SecretStr | None,
    *,
    name: str = "The secret",
    min_length: int = MIN_SECRET_LENGTH,
    placeholders: Collection[str] = (),
) -> list[str]:
    """What is wrong with a secret, as sentences for a startup log; ``[]`` when nothing is
    (keksdose ``is_placeholder_secret``, kastlan ``validate_security``)::

        problems = [
            *secret_problems(s.jwt_secret, name="KASTLAN_JWT_SECRET"),
            *secret_problems(s.totp_seal_key, name="KASTLAN_TOTP_SEAL_KEY",
                             placeholders={"another-long-random-string-min-32-chars"}),
        ]
        if problems and is_production(s):
            raise RuntimeError("Refusing to start in production: " + "; ".join(problems))

    * **not set** — ``None``, empty or only whitespace (and nothing else is said);
    * **a placeholder** — :data:`PLACEHOLDER_SECRET` anywhere in it, or one of
      ``placeholders``, the app's own public values that don't say "change me" (a code
      default, a template line; copies of a template outlive its next edit). A placeholder
      of any length is public: kastlan's ``change-me-to-a-long-random-string-min-32-chars``
      passed its 32-character check (the reuse audit's proposal 11). Anyone who signs
      tokens with it lets a forged ``{"sub": "1", "role": "ADMIN"}`` in;
    * **too short** — fewer than ``min_length`` characters, surrounding whitespace not
      counted (a pasted Secret Manager payload's newline adds nothing).

    ``name`` begins each sentence: the variable to fix (``KASTLAN_JWT_SECRET``). The value
    itself is never in one, so the list can go to any log. Whether a problem is fatal is
    the app's: in production, refuse to start; on a laptop, a warning — :func:`check_startup`
    (0.33). A ``SecretStr`` is read as its text (0.33: ``JobsSettings.jobs_token``,
    ``EdgeSettings.edge_token``).
    """
    secret = _plain(value).strip()
    if not secret:
        return [f"{name} is not set"]
    problems: list[str] = []
    if PLACEHOLDER_SECRET.search(secret) or secret in placeholders:
        problems.append(f"{name} is a placeholder, public in the repository")
    if len(secret) < min_length:
        problems.append(f"{name} is too short ({len(secret)} characters; at least {min_length})")
    return problems


def distinct_secrets_problems(secrets: Mapping[str, str | SecretStr | None]) -> list[str]:
    """Each pair of secrets that are the same, as sentences for the startup log; ``[]`` when
    every one is its own (kastlan ``validate_security``'s "the seal key is the JWT secret")::

        problems += distinct_secrets_problems({
            "KASTLAN_JWT_SECRET": s.jwt_secret,
            "KASTLAN_TOTP_SEAL_KEY": s.totp_seal_key,
        })

    Two jobs on one key tie them together: rotating the signing key would lock every sealed
    second factor, and whoever learns one holds both. Surrounding whitespace is not counted,
    and an unset secret is no pair (:func:`secret_problems` says it is unset). Named in the
    mapping's order; the values are never in a sentence.
    """
    seen: dict[str, str] = {}
    problems: list[str] = []
    for name, value in secrets.items():
        secret = _plain(value).strip()
        if not secret:
            continue
        if secret in seen:
            problems.append(f"{name} is the same as {seen[secret]}; each must be its own")
        else:
            seen[secret] = name
    return problems


#: What Cloud Run sets in every service's container (``K_SERVICE``) and every job's
#: (``CLOUD_RUN_JOB``): either one present, the process is a deployment whatever its URL says.
CLOUD_RUN_VARIABLES = ("K_SERVICE", "CLOUD_RUN_JOB")


#: :func:`is_deployed`'s ``local_origins``: which origins are a laptop.
type LocalOrigins = Literal["private_network", "this_machine"]
#: :func:`is_deployed`'s ``blank_url``: what an empty ``app_base_url`` is.
type BlankUrl = Literal["deployed", "local"]
_LOCAL_ORIGINS: tuple[LocalOrigins, ...] = ("private_network", "this_machine")
_BLANK_URLS: tuple[BlankUrl, ...] = ("deployed", "local")


def is_deployed(
    app_base_url: str,
    *,
    environ: Mapping[str, str] | None = None,
    local_origins: LocalOrigins = "private_network",
    blank_url: BlankUrl = "deployed",
) -> bool:
    """Is this instance a deployment — served from an origin the internet can reach, or run by
    Cloud Run? (Staunlabor's ``Settings.deployed``, 0.33)::

        deployed = is_deployed(settings.app_base_url) or settings.deployment is Deployment.PRODUCTION

    * **Cloud Run** — :data:`CLOUD_RUN_VARIABLES` in ``environ`` (the process's own unless
      given): a service or a job there is a deployment, whatever its URL;
    * **the origin** — not a laptop's: a public host, and anything unreadable. Which origins
      are a laptop is ``local_origins`` (0.35):

      * ``"private_network"`` (the default) —
        :func:`~eifi1_server_kit.dev_switch.origin_is_local`: ``localhost``, a ``.local`` or
        ``.test`` name, a private address (a phone on the desk opening the dev server over the
        LAN) and, since 0.34, a machine's name without a dot (``http://bench-laptop:5175``);
      * ``"this_machine"`` (keksdose's ``app_base_url_is_remote``) — only what nothing but this
        machine reaches: ``localhost`` and a name under ``.localhost``, a loopback address
        (``127.0.0.1``, ``::1``), ``0.0.0.0`` and ``::``. A private address, a ``.local`` name
        and a dotless machine name are a deployment: a self-install on a server at home is one
        nobody watches, so its placeholder secret is refused, not warned about. Wider than
        keksdose's exact four (``localhost``, ``127.0.0.1``, ``0.0.0.0``, ``::1``): a
        ``.localhost`` name (RFC 6761), any other loopback address and ``::`` are a laptop here,
        reached from this machine alone like those four, so a placeholder secret there is no
        more exposed than on ``localhost``.

    * **an empty URL** — ``blank_url`` (0.35): ``"deployed"`` (the default; the doubt is a
      deployment) or ``"local"`` (keksdose's: an ``app_base_url`` set to nothing is a laptop).
      Only a blank value: one that is set and unreadable (``keksdose.app`` without its scheme)
      is a deployment either way, where keksdose's own reading called it a laptop.

    Both signals fail towards "deployed", so an instance that forgot a variable is still
    treated as the one the internet reaches. An app with an explicit signal of its own
    (Kurvenschmiede's ``KURVENSCHMIEDE_DEPLOYMENT``, kastlan's ``environment``) ORs it in: a
    deployment by either is one. Never the environment's name alone: those default to
    "development", and a deployment that forgot it would boot with a forgeable key. keksdose's
    reading, with Cloud Run's variables besides and this machine's wider set above::

        deployed = is_deployed(settings.app_base_url, local_origins="this_machine", blank_url="local")
    """
    if local_origins not in _LOCAL_ORIGINS:
        raise ValueError(f"local_origins is one of {', '.join(map(repr, _LOCAL_ORIGINS))}, not {local_origins!r}")
    if blank_url not in _BLANK_URLS:
        raise ValueError(f"blank_url is one of {', '.join(map(repr, _BLANK_URLS))}, not {blank_url!r}")
    variables = os.environ if environ is None else environ
    if any(variables.get(name) for name in CLOUD_RUN_VARIABLES):
        return True
    if not app_base_url.strip():
        return blank_url == "deployed"
    if local_origins == "this_machine":
        return not _origin_is_this_machine(app_base_url)
    return not origin_is_local(app_base_url)


def _origin_is_this_machine(url: str) -> bool:
    """Is the site at ``url`` reached from this machine alone: ``localhost`` or a name under
    ``.localhost`` (RFC 6761: loopback, whatever the network), a loopback address, or the
    unspecified one a dev server bound to every interface prints? Unreadable is not."""
    try:
        host = (urlsplit(url.strip()).hostname or "").rstrip(".")
    except ValueError:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


class StartupRefusedError(RuntimeError):
    """A deployment refused at start (:func:`check_startup`): ``problems`` are the sentences,
    the message is "Refusing to start a deployment: " and them, joined. A ``RuntimeError``, as
    the apps raised by hand, so a test that expects one passes unchanged."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("Refusing to start a deployment: " + "; ".join(self.problems) + ".")


def check_startup(problems: Sequence[str], *, deployed: bool, log: logging.Logger | None = None) -> None:
    """Refuse to start a deployment anybody could take over; on a laptop, say so (0.33)::

        def check_deployment(settings: Settings) -> None:
            deployed = is_deployed(settings.app_base_url)
            problems = secret_problems(settings.jwt_secret, name="STAUNLABOR_JWT_SECRET")
            if not rp_id_fits(settings.webauthn_rp_id, settings.app_base_url):
                problems.append("STAUNLABOR_WEBAUTHN_RP_ID is neither the site's host nor a suffix of it")
            if deployed:  # what only a deployment needs
                problems += secret_problems(settings.jobs_token, name="STAUNLABOR_JOBS_TOKEN")
            check_startup(problems, deployed=deployed)

    * **deployed**, any problem — :class:`StartupRefusedError`, every sentence in one message,
      so the operator fixes them in one round;
    * **not deployed** — each problem one WARNING, ``"<problem>. Development only."``, on
      ``log`` (the kit's ``eifi1_server_kit.settings`` unless given): a fresh checkout must
      boot with nothing configured, and say what a deployment would refuse.

    The list is the app's: :func:`secret_problems`, :func:`distinct_secrets_problems`,
    ``auth.passkeys.rp_id_fits``, and its own sentences. A sentence names the variable to fix
    and never a secret's value.
    """
    if not problems:
        return
    if deployed:
        raise StartupRefusedError(problems)
    for problem in problems:
        (log or logger).warning("%s. Development only.", problem)
