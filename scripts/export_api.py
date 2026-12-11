"""Export the kit's public API as JSON for the ui-kit showcase's "Server kit" group.

Marcel's decision (2026-10-07): the server kit's documentation joins the ui-kit showcase as
one site. ``scripts/check.sh`` runs this right after ``uv build``, so ``dist/`` holds
``server-kit-api.json`` beside the wheel, and ``release.yml`` (which uploads ``dist/*``)
attaches it to every release; the showcase pins a release's file, as an app pins the wheel.

Read from the INSTALLED package (``import eifi1_server_kit``) and its source, never by
hand, so it cannot drift from the code. Format version 1::

    {format: "eifi1-server-kit-api", version: 1, kit_version,
     modules: [{name, summary, doc, contract?: {doc, section}, members: [
       {name, kind: "function" | "class" | "model" | "enum" | "constant" | "protocol",
        signature, doc,
        fields?: [{name, type, default, doc}],   # pydantic models, dataclasses, named tuples
        values?: [{name, value}],                # enums
        value?: int | float | str | bool,        # a constant that is a plain literal
        methods?: [{name, signature, doc}]}]}],
     mails: [{id, title, locale, subject, html, parts: {lang, intro, body, cta, link, outro}}],
     branded_mails: [{id, locale, brand: {name, colour, on_colour, logo: {url, width, height} | null,
       font, button_radius, address: [str], links: {lang: [{label, url}]}}, html}]}

* **members** are each module's ``__all__``, in its order — public names only.
* **signature** is the code as written: ``pick[T](locale: str | None, texts: Mapping[str,
  T], *, fallback: Sequence[str] = FALLBACK_LOCALES) -> T`` for a function (``async``
  first for a coroutine, decorators first for a method), the class statement for a class
  (``@dataclass(frozen=True, slots=True) class Budget``), and the assignment for a constant
  (``RESET_TTL = timedelta(hours=1)``). Names, not values, so no memory address and no
  machine's path ever reaches the file.
* **doc** is the docstring verbatim (dedented), Sphinx roles and all — the showcase renders
  them. A constant's or a field's doc is its ``#:`` comment, as Sphinx reads it.
* **fields**: ``default`` is ``null`` for a required field, else the default's ``repr`` (or
  ``factory()``); a class-variable knob (``offered_locales``) is listed too, typed
  ``ClassVar[…]``.
* **value** (0.21) is a constant's value when it is a plain ``int``, ``float``, ``str`` or
  ``bool`` — ``MAX_PAGE_SIZE``'s ``200`` — so a TypeScript copy is checked against the
  number itself, not a parse of its signature (keksdose's audit F-63: its roster copies the
  page sizes by hand). An enum member, a tuple, a ``timedelta`` or a pattern has none.
  Additive: format version 1 still.
* **contract** is the ui-kit document and section the module implements, a path in
  ``Eifi1/ui-kit``; a tool that implements none (``eifi1_server_kit.dependency_audit``, 0.21) has no
  ``contract`` key, which the ui-kit's sync already reads as optional.
* **mails** are :func:`~eifi1_server_kit.mail.render_mail` over SYNTHETIC sample texts
  ("Ada's Garden Planner", ``example.com``) in ``en`` and ``de-CH``, so the showcase can
  preview the one layout every app's mails share. No real person, product or address.
* **parts** (0.39) are the words each sample mail's layout took, its placeholders filled:
  ``render_message(subject=…, **parts)`` is its ``html`` again. The showcase's designer
  lays them out with the brand a reader is designing.
* **branded_mails** (0.39) are samples under :class:`~eifi1_server_kit.mail.MailBrand`: every
  sample mail in every locale under a brand with a logo, an address and links per language,
  and one under a brand with none of them. ``brand`` is the brand's fields as JSON. The
  designer's copy of the branded layout is held to these byte for byte. Additive: format
  version 1 still.

Run ``uv run python scripts/export_api.py [--out PATH]``; the default is
``dist/server-kit-api.json``.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import enum
import importlib
import inspect
import json
import re
import sys
import textwrap
import typing
from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pydantic

import eifi1_server_kit
from eifi1_server_kit.mail import MailBrand, MailLink, MailLogo, MailText, pick_entry, render_mail

FORMAT = "eifi1-server-kit-api"
VERSION = 1
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "dist" / "server-kit-api.json"
PACKAGE = "eifi1_server_kit"

#: Every public module, in the showcase's order, with the ui-kit contract it implements —
#: ``None`` for a tool that implements none (the dependency audit, 0.21), which then has no
#: ``contract`` in the export.
MODULES: tuple[tuple[str, str | None, str | None], ...] = (
    ("eifi1_server_kit.auth", "docs/auth-harmonization.md", "§8"),
    # The account layer (0.29, layer 2): its ports, the service over them, the routes (behind the
    # `fastapi` extra), the kit's account mails and the passkey ceremonies (the `passkeys` extra).
    ("eifi1_server_kit.auth.ports", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.service", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.router", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.jobs", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.mails", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.passkeys", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.sql", "docs/auth-harmonization.md", "§12"),
    # The ports' ready signer and hasher (0.30), behind the `jwt` and `bcrypt` extras.
    ("eifi1_server_kit.auth.jwt_signer", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.auth.bcrypt_hasher", "docs/auth-harmonization.md", "§12"),
    # The ports' ready seal for the TOTP secret (0.32), behind the `seal` extra.
    ("eifi1_server_kit.auth.seal", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.user_admin", "docs/user-admin-harmonization.md", "§7"),
    # The admin half of the account layer (0.30, layer 2): its ports beside the account
    # layer's, the admin scope, the service, and the routes (behind the `fastapi` extra).
    ("eifi1_server_kit.user_admin.ports", "docs/auth-harmonization.md", "§12"),
    ("eifi1_server_kit.user_admin.scope", "docs/auth-harmonization.md", "§12.4"),
    ("eifi1_server_kit.user_admin.service", "docs/user-admin-harmonization.md", "§3, §4, §6.4"),
    ("eifi1_server_kit.user_admin.router", "docs/auth-harmonization.md", "§12"),
    # Teams, opt-in (0.32): Kurvenschmiede's groups of accounts, their managers and the invitations
    # into them — the groups of §11, lifted with their wire shapes.
    ("eifi1_server_kit.teams", "docs/user-admin-harmonization.md", "§11"),
    # Their routes, behind the `fastapi` extra: a member's and a manager's `/teams`, the admin's
    # `/admin/teams`.
    ("eifi1_server_kit.teams.router", "docs/user-admin-harmonization.md", "§11"),
    # Their ready tables and store, behind the `sql` extra: Kurvenschmiede's, column for column.
    ("eifi1_server_kit.teams.sql", "docs/user-admin-harmonization.md", "§11"),
    ("eifi1_server_kit.settings", "docs/settings-harmonization.md", "§6"),
    ("eifi1_server_kit.demo", "docs/landing-demo-harmonization.md", "§6"),
    # Its layer 2 (0.34, round B): the demo's accounts over the account table (`sql`) and the
    # start's route (`fastapi`).
    ("eifi1_server_kit.demo.sql", "docs/landing-demo-harmonization.md", "§5"),
    ("eifi1_server_kit.demo.router", "docs/landing-demo-harmonization.md", "§5"),
    ("eifi1_server_kit.dev_switch", "docs/top-bar-harmonization.md", "§2.7, §6.1, §6.2, §6.3"),
    # Its two routes (0.33), behind the `fastapi` extra: the gate first, the app's writes behind
    # a `DevSwitcher`.
    ("eifi1_server_kit.dev_switch.router", "docs/top-bar-harmonization.md", "§2.7, §6.1, §6.2, §6.3"),
    ("eifi1_server_kit.billing", "docs/billing-harmonization.md", "§10, §14"),
    # Billing layer 2 (0.34): the ports and the service over them, the routes (behind the
    # `fastapi` extra) and the tables as column mixins (behind `sql`).
    ("eifi1_server_kit.billing.ports", "docs/billing-harmonization.md", "§4, §5, §6, §14.7"),
    ("eifi1_server_kit.billing.service", "docs/billing-harmonization.md", "§4, §5, §6, §14.7"),
    ("eifi1_server_kit.billing.router", "docs/billing-harmonization.md", "§4, §5, §6"),
    ("eifi1_server_kit.billing.sql", "docs/billing-harmonization.md", "§3.2, §5, §14.7"),
    ("eifi1_server_kit.jobs", "docs/billing-harmonization.md", "§14.7"),
    # The registry's one route (0.34, round B), behind the `fastapi` extra: kastlan's and keksdose's.
    ("eifi1_server_kit.jobs.router", "docs/billing-harmonization.md", "§14.7"),
    ("eifi1_server_kit.mail", "docs/auth-harmonization.md", "§8"),
    # A change to the terms or the privacy policy, announced by mail and in the app (0.22):
    # decision 10 of §2, the decisions.
    ("eifi1_server_kit.legal", "docs/legal-harmonization.md", "§2"),
    # Its layer 2 (0.34, round B): the record of who was mailed, the admin's send and the daily
    # send; the table and its store behind `sql`, the routes behind `fastapi`.
    ("eifi1_server_kit.legal.service", "docs/legal-harmonization.md", "§2"),
    ("eifi1_server_kit.legal.sql", "docs/legal-harmonization.md", "§2"),
    ("eifi1_server_kit.legal.router", "docs/legal-harmonization.md", "§2"),
    ("eifi1_server_kit.notifications", "docs/notifications-harmonization.md", "§3, §4.1, §9, §10"),
    # The inbox's routes and the queue's jobs route (0.16), behind the `fastapi` extra; the
    # inbox's port, the queue and its service come with `eifi1_server_kit.notifications`.
    ("eifi1_server_kit.notifications.router", "docs/notifications-harmonization.md", "§10.1, §10.4"),
    # The settings and the one-click unsubscribe (0.34, round B), behind the `fastapi` extra; the
    # switches' table and store behind `sql`; their port and flows come with the package.
    ("eifi1_server_kit.notifications.settings_router", "docs/notifications-harmonization.md", "§3.2, §3.6, §3.8"),
    ("eifi1_server_kit.notifications.sql", "docs/notifications-harmonization.md", "§3.2"),
    ("eifi1_server_kit.feedback", "docs/feedback-harmonization.md", "§3, §11"),
    # Layer 2's routes, behind the `fastapi` extra; its ports and service come with
    # `eifi1_server_kit.feedback`.
    ("eifi1_server_kit.feedback.router", "docs/server-services-harmonization.md", "§2.9"),
    # Layer 2's ready tables and stores (0.31), behind the `sql` extra, as the accounts' are.
    ("eifi1_server_kit.feedback.sql", "docs/server-services-harmonization.md", "§2"),
    # The feedback loop (0.34, round B): Kurvenschmiede's command on the service and the app's
    # stores, no FastAPI — the CLI server-services §2.1 names.
    ("eifi1_server_kit.feedback.loop", "docs/server-services-harmonization.md", "§2.1"),
    ("eifi1_server_kit.tours", "docs/tours-harmonization.md", "§10.2, §10.3"),
    ("eifi1_server_kit.tours.router", "docs/tours-harmonization.md", "§10.3"),
    # The ready table and its store (0.34, round B), behind the `sql` extra: Kurvenschmiede's and
    # kastlan's `tour_completions`, column for column.
    ("eifi1_server_kit.tours.sql", "docs/tours-harmonization.md", "§10.2"),
    ("eifi1_server_kit.uploads", "docs/feedback-harmonization.md", "§3.5"),
    # The apps' stored files (0.26): what an app's storage port (§2.5) keeps its files in.
    ("eifi1_server_kit.objects", "docs/server-services-harmonization.md", "§2.5"),
    ("eifi1_server_kit.limiter", "docs/feedback-harmonization.md", "§3.5, §3.6"),
    ("eifi1_server_kit.errors", "docs/feedback-harmonization.md", "§3.7"),
    # Layer 2's clock, shared by the feedback service and the translation review (0.10).
    ("eifi1_server_kit.clock", "docs/server-services-harmonization.md", "§6.2"),
    ("eifi1_server_kit.translation_review", "docs/i18n-harmonization.md", "§2"),
    # The translation review's routes (0.10), behind the `fastapi` extra, as feedback's.
    ("eifi1_server_kit.translation_review.router", "docs/server-services-harmonization.md", "§6.2"),
    # The verdicts' ready table and store (0.31), behind the `sql` extra.
    ("eifi1_server_kit.translation_review.sql", "docs/server-services-harmonization.md", "§6.2"),
    # The showcase reviews translations across origins: the review contract's routes.
    ("eifi1_server_kit.cors", "docs/i18n-harmonization.md", "§2"),
    # Local-first sync, the server half (0.15): keksdose's /sync protocol, shared with kastlan;
    # its named scopes (0.16, `sync.scopes`, re-exported by the package).
    ("eifi1_server_kit.sync", "docs/local-first-harmonization.md", "§1.5, §1.6, §2.4"),
    # Every backend's gate (0.21): the dependency audit, a command rather than a contract.
    ("eifi1_server_kit.dependency_audit", None, None),
    # The apps' own plumbing, lifted from their copies (0.33, round A of the kit inventory):
    # no ui-kit contract describes it. The routes built once (the `fastapi` extra).
    ("eifi1_server_kit.app_routes", None, None),
    # The database, its settings and the unit of work (the `sql` extra), and the request's
    # session as function-scoped FastAPI dependencies (with the `fastapi` extra).
    ("eifi1_server_kit.database", None, None),
    ("eifi1_server_kit.database.dependencies", None, None),
    # The schema-drift check at boot, advisory or refusing (Alembic, the app's, read lazily).
    ("eifi1_server_kit.database.schema", None, None),
    # The running version, its changelog and the health check; its two routes behind `fastapi`.
    ("eifi1_server_kit.version", None, None),
    ("eifi1_server_kit.version.router", None, None),
    # One line per API request, nothing of the visitor (layer 1, a pure ASGI middleware).
    ("eifi1_server_kit.request_log", None, None),
    # The PostgreSQL pytest plugin for an app's tests: a database per worker, the safe drop, the
    # guard against the developer's database, models equal migrations.
    ("eifi1_server_kit.database.testing", None, None),
    # The repository tooling every app copied (0.33): the Dependabot check before a push, and the
    # local PostgreSQL's one-time setup — commands, as the dependency audit.
    ("eifi1_server_kit.dependency_check", None, None),
    ("eifi1_server_kit.database.local_setup", None, None),
    # OpenTelemetry metrics pushed over OTLP (0.34, round C): keksdose's generic instruments and
    # the hooks for an app's own, behind the `otel` extra.
    ("eifi1_server_kit.metrics", None, None),
    # Encryption at rest (0.34): the key ring, its setting and the formats onto it (the `seal`
    # extra); the column types and the rotation (with `sql`). No ui-kit contract describes it.
    ("eifi1_server_kit.at_rest", None, None),
    ("eifi1_server_kit.at_rest.sql", None, None),
    ("eifi1_server_kit.at_rest.rotation", None, None),
    # The help assistant (0.34), keksdose's and kastlan's port of it: no ui-kit contract yet. The
    # corpus script's helpers, the routes (the `fastapi` extra) and Gemini (the `gemini` extra).
    ("eifi1_server_kit.assistant", None, None),
    ("eifi1_server_kit.assistant.corpus_build", None, None),
    ("eifi1_server_kit.assistant.router", None, None),
    ("eifi1_server_kit.assistant.gemini", None, None),
)

Json = dict[str, Any]

_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+")


def _repr(value: object) -> str:
    """``repr`` without a memory address, so the file is the same on every run."""
    return _ADDRESS.sub("", repr(value))


# --- source ------------------------------------------------------------------------------


@cache
def _module_source(module_name: str) -> tuple[str, ast.Module]:
    source = inspect.getsource(importlib.import_module(module_name))
    return source, ast.parse(source)


def _object_source(obj: object) -> tuple[list[str], ast.stmt] | None:
    """The dedented source lines of a class or function and its statement; ``None`` for an
    object without source (a generated class)."""
    try:
        source = textwrap.dedent(inspect.getsource(obj))  # type: ignore[arg-type]
    except OSError, TypeError:
        return None
    return source.splitlines(), ast.parse(source).body[0]


def _comment_doc(lines: Sequence[str], lineno: int) -> str:
    """The ``#:`` comment block right above line ``lineno`` (1-based), as Sphinx reads it."""
    block: list[str] = []
    index = lineno - 2
    while index >= 0 and lines[index].strip().startswith("#:"):
        block.insert(0, lines[index].strip()[2:].removeprefix(" "))
        index -= 1
    return "\n".join(block)


def _docstring(node: ast.AST | None) -> str:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Module):
        return ast.get_docstring(node) or ""
    return ""


# --- signatures --------------------------------------------------------------------------


def _parameter(arg: ast.arg, default: ast.expr | None) -> str:
    text = arg.arg
    if arg.annotation is not None:
        text += f": {ast.unparse(arg.annotation)}"
        if default is not None:
            text += f" = {ast.unparse(default)}"
    elif default is not None:
        text += f"={ast.unparse(default)}"
    return text


def _parameters(args: ast.arguments, *, drop_first: bool) -> str:
    """PEP 8's spacing (``x: int = 1``, ``x=1``), which ``ast.unparse`` does not keep."""
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults += args.defaults
    pairs = list(zip(positional, defaults, strict=True))
    positional_only = len(args.posonlyargs)
    if drop_first and pairs:
        pairs = pairs[1:]
        positional_only = max(positional_only - 1, 0)
    parts = [_parameter(arg, default) for arg, default in pairs]
    if positional_only:
        parts.insert(positional_only, "/")
    if args.vararg is not None:
        parts.append("*" + _parameter(args.vararg, None))
    elif args.kwonlyargs:
        parts.append("*")
    parts += [_parameter(arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)]
    if args.kwarg is not None:
        parts.append("**" + _parameter(args.kwarg, None))
    return ", ".join(parts)


def _type_params(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    return f"[{', '.join(ast.unparse(param) for param in node.type_params)}]" if node.type_params else ""


def _decorators(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> list[str]:
    return [ast.unparse(decorator) for decorator in node.decorator_list]


def _function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef, *, method: bool = False) -> str:
    decorators = _decorators(node)
    prefix = "".join(f"@{decorator} " for decorator in decorators)
    if isinstance(node, ast.AsyncFunctionDef):
        prefix += "async "
    returns = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    if {"property", "computed_field"} & set(decorators):
        return f"{prefix}{node.name}{returns}"
    drop_first = method and "staticmethod" not in decorators
    return f"{prefix}{node.name}{_type_params(node)}({_parameters(node.args, drop_first=drop_first)}){returns}"


def _class_signature(node: ast.ClassDef) -> str:
    prefix = "".join(f"@{decorator} " for decorator in _decorators(node))
    bases = [ast.unparse(base) for base in node.bases]
    bases += [f"{keyword.arg}={ast.unparse(keyword.value)}" for keyword in node.keywords]
    arguments = f"({', '.join(bases)})" if bases else ""
    return f"{prefix}class {node.name}{_type_params(node)}{arguments}"


# --- members -----------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class _Declared:
    """A name annotated in a class body: its annotation, its value and its ``#:`` doc."""

    annotation: str
    value: str | None
    doc: str

    @property
    def is_class_var(self) -> bool:
        return self.annotation.startswith(("ClassVar", "typing.ClassVar"))


def _declared(cls: type) -> dict[str, _Declared]:
    """Every annotated name in the bodies of ``cls`` and its kit bases, the nearest winning."""
    declared: dict[str, _Declared] = {}
    for klass in reversed(cls.__mro__):
        if not klass.__module__.startswith(PACKAGE):
            continue
        found = _object_source(klass)
        if found is None:
            continue
        lines, node = found
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                declared[statement.target.id] = _Declared(
                    annotation=ast.unparse(statement.annotation),
                    value=ast.unparse(statement.value) if statement.value is not None else None,
                    doc=_comment_doc(lines, statement.lineno),
                )
    return declared


def _type_name(annotation: object) -> str:
    if isinstance(annotation, type) and not typing.get_args(annotation):
        return annotation.__qualname__
    return _repr(annotation).replace("typing.", "")


def _fields(cls: type) -> list[Json] | None:
    declared = _declared(cls)
    fields: list[Json] = []
    if issubclass(cls, pydantic.BaseModel):
        for name, info in cls.model_fields.items():
            source = declared.get(name)
            if info.is_required():
                default = None
            elif info.default_factory is not None:
                default = f"{getattr(info.default_factory, '__name__', 'factory')}()"
            else:
                default = _repr(info.default)
            fields.append(
                {
                    "name": name,
                    "type": source.annotation if source else _type_name(info.annotation),
                    "default": default,
                    "doc": (source.doc if source else "") or info.description or "",
                }
            )
    elif dataclasses.is_dataclass(cls):
        for item in dataclasses.fields(cls):
            source = declared.get(item.name)
            if item.default is not dataclasses.MISSING:
                default = _repr(item.default)
            elif item.default_factory is not dataclasses.MISSING:
                default = f"{getattr(item.default_factory, '__name__', 'factory')}()"
            else:
                default = None
            fields.append(
                {
                    "name": item.name,
                    "type": source.annotation if source else str(item.type),
                    "default": default,
                    "doc": source.doc if source else "",
                }
            )
    elif issubclass(cls, tuple) and hasattr(cls, "_fields"):
        defaults: Mapping[str, object] = getattr(cls, "_field_defaults", {})
        for name in cls._fields:
            source = declared.get(name)
            fields.append(
                {
                    "name": name,
                    "type": source.annotation if source else "",
                    "default": _repr(defaults[name]) if name in defaults else None,
                    "doc": source.doc if source else "",
                }
            )
    else:
        return None
    # The class-variable knobs an app sets in its subclass (``offered_locales``).
    for name, source in declared.items():
        if source.is_class_var and not name.startswith("_"):
            fields.append(
                {"name": name, "type": source.annotation, "default": _repr(getattr(cls, name)), "doc": source.doc}
            )
    return fields


def _methods(node: ast.ClassDef) -> list[Json]:
    methods: list[Json] = []
    for statement in node.body:
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if statement.name.startswith("_") and statement.name not in {"__init__", "__call__"}:
            continue
        methods.append(
            {
                "name": statement.name,
                "signature": _function_signature(statement, method=True),
                "doc": _docstring(statement),
            }
        )
    return methods


def _class_kind(cls: type) -> str:
    if issubclass(cls, enum.Enum):
        return "enum"
    if issubclass(cls, pydantic.BaseModel):
        return "model"
    if typing.is_protocol(cls):
        return "protocol"
    return "class"


def _describe_class(name: str, cls: type) -> Json:
    found = _object_source(cls)
    node = found[1] if found is not None and isinstance(found[1], ast.ClassDef) else None
    member: Json = {
        "name": name,
        "kind": _class_kind(cls),
        "signature": _class_signature(node) if node is not None else f"class {cls.__qualname__}",
        "doc": _docstring(node) if node is not None else inspect.cleandoc(cls.__doc__ or ""),
    }
    if (fields := _fields(cls)) is not None:
        member["fields"] = fields
    if issubclass(cls, enum.Enum):
        member["values"] = [
            {"name": item.name, "value": item.value if isinstance(item.value, str | int) else _repr(item.value)}
            for item in cls
        ]
    if node is not None and (methods := _methods(node)):
        member["methods"] = methods
    return member


def _describe_function(name: str, function: object) -> Json:
    found = _object_source(function)
    if found is not None and isinstance(found[1], ast.FunctionDef | ast.AsyncFunctionDef):
        return {
            "name": name,
            "kind": "function",
            "signature": _function_signature(found[1]),
            "doc": _docstring(found[1]),
        }
    return {  # pragma: no cover - every public function of the kit has source
        "name": name,
        "kind": "function",
        "signature": f"{name}{inspect.signature(function)}",  # type: ignore[arg-type]
        "doc": inspect.cleandoc(getattr(function, "__doc__", None) or ""),
    }


def _assignment(module_name: str, name: str) -> tuple[str, ast.stmt] | None:
    """Where ``name`` is assigned at the top of ``module_name`` — or declared with a ``type``
    statement (``type Clock = Callable[[], datetime]``) — following ``from … import``."""
    _, tree = _module_source(module_name)
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        ):
            return module_name, statement
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == name
        ):
            return module_name, statement
        if isinstance(statement, ast.TypeAlias) and statement.name.id == name:
            return module_name, statement
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.module and statement.module.startswith(PACKAGE):
            for alias in statement.names:
                if (alias.asname or alias.name) == name:
                    return _assignment(statement.module, alias.name)
    return None


def _describe_constant(module_name: str, name: str, value: object) -> Json:
    found = _assignment(module_name, name)
    if found is None:  # pragma: no cover - every public constant of the kit is assigned in its source
        return {"name": name, "kind": "constant", "signature": f"{name} = {_repr(value)}", "doc": ""}
    home, statement = found
    source, _ = _module_source(home)
    described: Json = {
        "name": name,
        "kind": "constant",
        "signature": ast.get_source_segment(source, statement) or f"{name} = {_repr(value)}",
        "doc": _comment_doc(source.splitlines(), statement.lineno),
    }
    # The exact types: an enum member is a str or an int too, and is described by its enum.
    if type(value) in _LITERAL_TYPES:
        described["value"] = value
    return described


#: The constants whose value the export carries as it is (format note **value**).
_LITERAL_TYPES: tuple[type, ...] = (int, float, str, bool)


def describe_member(module: ModuleType, name: str) -> Json:
    """One public name of ``module`` in the format's shape."""
    value = getattr(module, name)
    if inspect.isclass(value):
        return _describe_class(name, value)
    if inspect.isfunction(value) or inspect.isbuiltin(value):
        return _describe_function(name, value)
    wrapped = getattr(value, "_get_wrapped_function", None)
    if callable(wrapped):  # a pytest fixture (0.33, database.testing): its function, decorator and all
        return _describe_function(name, wrapped())
    return _describe_constant(module.__name__, name, value)


def _summary(doc: str) -> str:
    """The docstring's first paragraph, on one line."""
    return " ".join(doc.split("\n\n", 1)[0].split())


def describe_module(module_name: str, contract_doc: str | None, section: str | None) -> Json:
    module = importlib.import_module(module_name)
    exported = getattr(module, "__all__", None)
    if exported is None:
        raise RuntimeError(f"{module_name} has no __all__: say which names are public")
    doc = inspect.cleandoc(module.__doc__ or "")
    described: Json = {"name": module_name, "summary": _summary(doc), "doc": doc}
    if contract_doc is not None and section is not None:
        described["contract"] = {"doc": contract_doc, "section": section}
    described["members"] = [describe_member(module, name) for name in exported]
    return described


# --- mails -------------------------------------------------------------------------------

#: Synthetic sample mails for the showcase's preview: (id, title, texts, link, values).
#: "Ada's Garden Planner" is no product, and every address is on example.com.
SAMPLE_MAILS: tuple[tuple[str, str, Mapping[str, MailText], str, Mapping[str, Any]], ...] = (
    (
        "password-reset",
        "Reset your password",
        {
            "en": MailText(
                subject="Reset your password",
                intro="Hello {name},",
                body=(
                    "Someone asked to reset the password of your Ada's Garden Planner account. "
                    "The link works for {hours} hour, and only once."
                ),
                cta="Reset your password",
                outro="If that wasn't you, ignore this mail: your password stays as it is.",
            ),
            "de-CH": MailText(
                subject="Passwort zurücksetzen",
                intro="Hallo {name}",
                body=(
                    "Jemand möchte das Passwort Ihres Kontos bei Ada's Garden Planner zurücksetzen. "
                    "Der Link gilt {hours} Stunde lang und nur einmal."
                ),
                cta="Passwort zurücksetzen",
                outro="Falls Sie das nicht waren, ignorieren Sie diese Mail: Ihr Passwort bleibt, wie es ist.",
            ),
        },
        "https://garden.example.com/reset-password?token=sample-token",
        {"name": "Ada", "hours": "1"},
    ),
    (
        "email-change",
        "Confirm your new address",
        {
            "en": MailText(
                subject="Confirm your new address",
                intro="Hello {name},",
                body=(
                    "Confirm that {address} is your new address for Ada's Garden Planner. "
                    "Until you do, you sign in with your current one. The link works for {hours} hours."
                ),
                cta="Confirm the address",
                outro="If you didn't ask for this, ignore this mail and nothing changes.",
            ),
            "de-CH": MailText(
                subject="Bestätigen Sie Ihre neue Adresse",
                intro="Hallo {name}",
                body=(
                    "Bestätigen Sie, dass {address} Ihre neue Adresse bei Ada's Garden Planner ist. "
                    "Bis dahin melden Sie sich mit der bisherigen an. Der Link gilt {hours} Stunden."
                ),
                cta="Adresse bestätigen",
                outro="Falls Sie das nicht verlangt haben, ignorieren Sie diese Mail; es ändert sich nichts.",
            ),
        },
        "https://garden.example.com/settings/account?email-token=sample-token",
        {"name": "Ada", "address": "ada.example@example.com", "hours": "48"},
    ),
    (
        "notice",
        "A plain notice",
        {
            "en": MailText(
                subject="Your password was changed",
                intro="Hello {name},",
                body=(
                    "The password of your Ada's Garden Planner account was changed on {date}. "
                    "If that was you, there is nothing to do."
                ),
                cta="Review your sessions",
                outro="If it wasn't you, reset your password now and write to support@example.com.",
            ),
            "de-CH": MailText(
                subject="Ihr Passwort wurde geändert",
                intro="Hallo {name}",
                body=(
                    "Das Passwort Ihres Kontos bei Ada's Garden Planner wurde am {date} geändert. "
                    "Wenn Sie das waren, ist nichts zu tun."
                ),
                cta="Sitzungen ansehen",
                outro="Falls nicht, setzen Sie Ihr Passwort jetzt zurück und schreiben Sie an support@example.com.",
            ),
        },
        "https://garden.example.com/settings/security",
        {"name": "Ada", "date": "7.10.2026"},
    ),
)

#: The locales every sample is rendered in.
MAIL_LOCALES: tuple[str, ...] = ("en", "de-CH")


def _parts(locale: str, texts: Mapping[str, MailText], link: str, values: Mapping[str, Any]) -> Json:
    """The words the layout takes for ``locale``, filled in as :meth:`MailText.render` fills them."""
    lang, text = pick_entry(locale, texts)
    intro, body, cta, outro = (part.format_map(values) for part in (text.intro, text.body, text.cta, text.outro))
    return {"lang": lang, "intro": intro, "body": body, "cta": cta, "link": link, "outro": outro}


def sample_mails() -> list[Json]:
    """Each sample rendered through the kit's one layout, in every locale of
    :data:`MAIL_LOCALES`, with the words it took."""
    mails: list[Json] = []
    for mail_id, title, texts, link, values in SAMPLE_MAILS:
        for locale in MAIL_LOCALES:
            message = render_mail(locale, texts, link=link, **values)
            mails.append(
                {
                    "id": mail_id,
                    "title": title,
                    "locale": locale,
                    "subject": message.subject,
                    "html": message.html,
                    "parts": _parts(locale, texts, link, values),
                }
            )
    return mails


#: The sample brands (0.39): one with every part a brand can have — a logo, a typeface with
#: quotes to escape, an address and links per language — and one with only a name and a
#: light colour, which takes a dark label. Synthetic, like the mails.
SAMPLE_BRANDS: tuple[MailBrand, ...] = (
    MailBrand(
        name="Ada's Garden Planner",
        colour="#1d6b46",
        logo=MailLogo("https://garden.example.com/mail-logo.png", 160, 40),
        font="'Garden Sans', Arial, Helvetica, sans-serif",
        button_radius=8,
        address=("Ada's Garden Planner Ltd", "1 Example Road, Example Town"),
        links={
            "de": (
                MailLink("Impressum", "https://garden.example.com/de/impressum"),
                MailLink("Datenschutz", "https://garden.example.com/de/datenschutz"),
            ),
            "en": (
                MailLink("Imprint", "https://garden.example.com/imprint"),
                MailLink("Privacy", "https://garden.example.com/privacy"),
            ),
        },
    ),
    MailBrand(name="Ada's Garden Planner", colour="#f2c94c", on_colour="#1f2937"),
)


def brand_json(brand: MailBrand) -> Json:
    """A :class:`MailBrand`'s fields as JSON, every one, so a copy of the layout gets all of them."""
    logo = brand.logo
    return {
        "name": brand.name,
        "colour": brand.colour,
        "on_colour": brand.on_colour,
        "logo": None if logo is None else {"url": logo.url, "width": logo.width, "height": logo.height},
        "font": brand.font,
        "button_radius": brand.button_radius,
        "address": list(brand.address),
        "links": {lang: [{"label": item.label, "url": item.url} for item in row] for lang, row in brand.links.items()},
    }


def branded_mails() -> list[Json]:
    """The first brand over every sample in every locale; the second over the first sample in
    the first locale, which is all its branch of the layout needs."""
    full, bare = SAMPLE_BRANDS
    runs = [(full, sample, locale) for sample in SAMPLE_MAILS for locale in MAIL_LOCALES]
    runs.append((bare, SAMPLE_MAILS[0], MAIL_LOCALES[0]))
    mails: list[Json] = []
    for brand, (mail_id, _title, texts, link, values), locale in runs:
        message = render_mail(locale, texts, link=link, brand=brand, **values)
        mails.append({"id": mail_id, "locale": locale, "brand": brand_json(brand), "html": message.html})
    return mails


# --- the file ----------------------------------------------------------------------------


def build() -> Json:
    """The whole export, as the JSON object written to the file."""
    return {
        "format": FORMAT,
        "version": VERSION,
        "kit_version": eifi1_server_kit.__version__,
        "modules": [describe_module(name, doc, section) for name, doc, section in MODULES],
        "mails": sample_mails(),
        "branded_mails": branded_mails(),
    }


def render(data: Json) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"where to write (default: {DEFAULT_OUT})")
    arguments = parser.parse_args(argv)
    out: Path = arguments.out
    text = render(build())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.encode()):,} bytes, {len(MODULES)} modules")
    return 0


if __name__ == "__main__":
    sys.exit(main())
