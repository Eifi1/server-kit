"""The API export for the ui-kit showcase (``scripts/export_api.py``): it runs, and its JSON
has format version 1's shape — every public module, every exported name, synthetic mails."""

from __future__ import annotations

import importlib
import importlib.util
import json
import pkgutil
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

import eifi1_server_kit
from eifi1_server_kit.mail import MailBrand, MailLink, MailLogo, render_message

ROOT = Path(__file__).resolve().parents[1]


def _exporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_api", ROOT / "scripts" / "export_api.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first, as an import would: its dataclass looks its module up while defined.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- format version 1, as the showcase reads it --------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Field(_Strict):
    name: str
    type: str
    default: str | None
    doc: str


class _Value(_Strict):
    name: str
    value: str | int


class _Method(_Strict):
    name: str
    signature: str = Field(min_length=1)
    doc: str


class _Member(_Strict):
    name: str
    kind: Literal["function", "class", "model", "enum", "constant", "protocol"]
    signature: str = Field(min_length=1)
    doc: str
    fields: list[_Field] | None = None
    values: list[_Value] | None = None
    value: bool | int | float | str | None = None
    methods: list[_Method] | None = None


class _Contract(_Strict):
    doc: str = Field(pattern=r"^docs/[a-z0-9-]+-harmonization\.md$")
    section: str = Field(pattern=r"^§\d+(\.\d+)?(, §\d+(\.\d+)?)*$")


class _Module(_Strict):
    name: str
    summary: str = Field(min_length=1)
    doc: str = Field(min_length=1)
    contract: _Contract | None = None
    members: list[_Member] = Field(min_length=1)


class _Parts(_Strict):
    lang: str
    intro: str
    body: str
    cta: str
    link: str
    outro: str


class _Mail(_Strict):
    id: str
    title: str
    locale: str
    subject: str
    html: str
    parts: _Parts


class _Logo(_Strict):
    url: str
    width: int
    height: int


class _Link(_Strict):
    label: str
    url: str


class _Brand(_Strict):
    name: str
    colour: str
    on_colour: str
    logo: _Logo | None
    font: str
    button_radius: int
    address: list[str]
    links: dict[str, list[_Link]]


class _BrandedMail(_Strict):
    id: str
    locale: str
    brand: _Brand
    html: str


class _Export(_Strict):
    format: Literal["eifi1-server-kit-api"]
    version: Literal[1]
    kit_version: str
    modules: list[_Module]
    mails: list[_Mail]
    branded_mails: list[_BrandedMail]


@pytest.fixture(scope="module")
def exporter() -> ModuleType:
    return _exporter()


@pytest.fixture(scope="module")
def data(exporter: ModuleType) -> dict[str, Any]:
    built: dict[str, Any] = exporter.build()
    return built


def test_the_export_has_format_version_1s_shape(data: dict[str, Any]) -> None:
    export = _Export.model_validate(data)
    assert export.kit_version == eifi1_server_kit.__version__
    # It survives the trip through JSON unchanged: nothing but JSON types in it.
    assert json.loads(json.dumps(data)) == data


#: The apps' plumbing and repository tooling (0.33, round A of the kit inventory): lifted from their
#: copies, no ui-kit contract behind it, so exported without one, in the exporter's order.
PLUMBING = (
    "eifi1_server_kit.app_routes",
    "eifi1_server_kit.database",
    "eifi1_server_kit.database.dependencies",
    "eifi1_server_kit.database.schema",
    "eifi1_server_kit.version",
    "eifi1_server_kit.version.router",
    "eifi1_server_kit.request_log",
    "eifi1_server_kit.database.testing",
    "eifi1_server_kit.dependency_check",
    "eifi1_server_kit.database.local_setup",
    "eifi1_server_kit.metrics",
    # Encryption at rest (0.34, round C): Kurvenschmiede's key ring, no ui-kit contract behind it.
    "eifi1_server_kit.at_rest",
    "eifi1_server_kit.at_rest.sql",
    "eifi1_server_kit.at_rest.rotation",
)
#: The help assistant (0.34): lifted from keksdose and kastlan, no ui-kit contract yet.
ASSISTANT = (
    "eifi1_server_kit.assistant",
    "eifi1_server_kit.assistant.corpus_build",
    "eifi1_server_kit.assistant.router",
    "eifi1_server_kit.assistant.gemini",
)


def test_every_public_module_is_exported_with_its_contract(data: dict[str, Any]) -> None:
    public = {
        f"eifi1_server_kit.{info.name}"
        for info in pkgutil.iter_modules(eifi1_server_kit.__path__)
        if not info.name.startswith("_")
    }
    # A submodule an app imports by its own path, not re-exported by its package: layer 2's
    # routes, behind the `fastapi` extra.
    public |= {
        # The account layer (0.29): its ports, service, mails and passkeys, beside its routes.
        "eifi1_server_kit.auth.mails",
        "eifi1_server_kit.auth.passkeys",
        "eifi1_server_kit.auth.ports",
        "eifi1_server_kit.auth.router",
        # The account layer's daily jobs as the scheduler's routes (0.31), behind `fastapi`.
        "eifi1_server_kit.auth.jobs",
        "eifi1_server_kit.auth.service",
        # The ready account tables and their stores (decision C), behind the `sql` extra.
        "eifi1_server_kit.auth.sql",
        # The ports' ready signer and hasher (0.30), behind the `jwt` and `bcrypt` extras.
        "eifi1_server_kit.auth.bcrypt_hasher",
        "eifi1_server_kit.auth.jwt_signer",
        # The ports' ready seal for the TOTP secret (0.32), behind the `seal` extra.
        "eifi1_server_kit.auth.seal",
        # The admin half (0.30): its ports, scope and service, beside its routes.
        "eifi1_server_kit.user_admin.ports",
        "eifi1_server_kit.user_admin.router",
        "eifi1_server_kit.user_admin.scope",
        "eifi1_server_kit.user_admin.service",
        # The request's session as FastAPI dependencies (0.33), beside the database's `sql` half.
        "eifi1_server_kit.database.dependencies",
        # The schema-drift check at boot (0.33), reading the app's Alembic lazily.
        "eifi1_server_kit.database.schema",
        # The PostgreSQL pytest plugin (0.33) for an app's tests.
        "eifi1_server_kit.database.testing",
        # The local PostgreSQL's one-time setup (0.33), a command run with `python -m`.
        "eifi1_server_kit.database.local_setup",
        # The dev switch's two routes (0.33), behind the `fastapi` extra.
        "eifi1_server_kit.dev_switch.router",
        "eifi1_server_kit.feedback.router",
        # The feedback's and the verdicts' ready tables and stores (0.31), behind the `sql` extra.
        "eifi1_server_kit.feedback.sql",
        "eifi1_server_kit.translation_review.sql",
        "eifi1_server_kit.notifications.router",
        # Billing layer 2 (0.34): its ports and service, its routes (behind the `fastapi` extra)
        # and its tables (behind `sql`).
        "eifi1_server_kit.billing.ports",
        "eifi1_server_kit.billing.router",
        "eifi1_server_kit.billing.service",
        "eifi1_server_kit.billing.sql",
        # The teams' routes (0.32), behind the `fastapi` extra, and their tables, behind `sql`.
        "eifi1_server_kit.teams.router",
        "eifi1_server_kit.teams.sql",
        "eifi1_server_kit.tours.router",
        # Round B (0.34): the layer-2 tables and routes the apps wrote three times.
        "eifi1_server_kit.tours.sql",
        "eifi1_server_kit.jobs.router",
        "eifi1_server_kit.feedback.loop",
        "eifi1_server_kit.legal.service",
        "eifi1_server_kit.legal.sql",
        "eifi1_server_kit.legal.router",
        "eifi1_server_kit.notifications.settings_router",
        "eifi1_server_kit.notifications.sql",
        "eifi1_server_kit.demo.sql",
        "eifi1_server_kit.demo.router",
        "eifi1_server_kit.translation_review.router",
        # The health and version routes (0.33), behind the `fastapi` extra.
        "eifi1_server_kit.version.router",
        # Encryption at rest's columns and rotation (0.34), behind the `sql` extra.
        "eifi1_server_kit.at_rest.rotation",
        "eifi1_server_kit.at_rest.sql",
        # The help assistant's corpus script helpers, routes and Gemini adapter (0.34).
        "eifi1_server_kit.assistant.corpus_build",
        "eifi1_server_kit.assistant.router",
        "eifi1_server_kit.assistant.gemini",
    }
    names = [module["name"] for module in data["modules"]]
    assert len(names) == len(set(names)) and set(names) == public, "a new module joins MODULES in the exporter"
    contracts = {module["name"]: module.get("contract") for module in data["modules"]}
    # Every module implements a ui-kit contract but the dependency audit, a command (0.21), and
    # the apps' plumbing lifted in 0.33 (round A of the kit inventory), which none describes.
    without = [name for name, contract in contracts.items() if contract is None]
    assert without == ["eifi1_server_kit.dependency_audit", *PLUMBING, *ASSISTANT]
    for name in without:
        assert "contract" not in next(module for module in data["modules"] if module["name"] == name)
    assert contracts["eifi1_server_kit.settings"] == {"doc": "docs/settings-harmonization.md", "section": "§6"}
    assert contracts["eifi1_server_kit.demo"] == {"doc": "docs/landing-demo-harmonization.md", "section": "§6"}
    assert contracts["eifi1_server_kit.billing"] == {"doc": "docs/billing-harmonization.md", "section": "§10, §14"}
    # 0.22: the legal change's list and mail serve decision 10, in §2 of the legal contract.
    assert contracts["eifi1_server_kit.legal"] == {"doc": "docs/legal-harmonization.md", "section": "§2"}
    # 0.16's named scopes are `sync`'s own (§2.4), re-exported from `sync.scopes`.
    assert contracts["eifi1_server_kit.sync"] == {
        "doc": "docs/local-first-harmonization.md",
        "section": "§1.5, §1.6, §2.4",
    }
    # 0.26's object store is what an app's storage port (§2.5) keeps its files in.
    assert contracts["eifi1_server_kit.objects"] == {"doc": "docs/server-services-harmonization.md", "section": "§2.5"}


def test_the_members_are_each_modules_all_in_order(data: dict[str, Any]) -> None:
    for module in data["modules"]:
        exported = importlib.import_module(module["name"]).__all__
        assert [member["name"] for member in module["members"]] == list(exported), module["name"]


def test_members_are_described_by_kind(data: dict[str, Any]) -> None:
    members = {(module["name"], member["name"]): member for module in data["modules"] for member in module["members"]}

    # A pytest fixture (0.33) is described by its function, decorator and all.
    fixture = members["eifi1_server_kit.database.testing", "postgres_worker_url"]
    assert fixture["kind"] == "function"
    assert fixture["signature"].startswith("@pytest.fixture(scope='session') postgres_worker_url(")
    assert fixture["doc"].startswith("This worker's own database")

    pick = members["eifi1_server_kit.mail", "pick"]
    assert pick["kind"] == "function"
    assert pick["signature"] == (
        "pick[T](locale: str | None, texts: Mapping[str, T], *, fallback: Sequence[str] = FALLBACK_LOCALES) -> T"
    )
    assert pick["doc"].startswith("The row of ``texts`` for ``locale``")

    status = members["eifi1_server_kit.feedback", "FeedbackStatus"]
    assert status["kind"] == "enum" and status["signature"] == "class FeedbackStatus(str, enum.Enum)"
    assert [value["name"] for value in status["values"]][:3] == ["OPEN", "READY", "REWORK"]

    token = members["eifi1_server_kit.auth", "TokenResponse"]
    assert token["kind"] == "model" and token["signature"] == "class TokenResponse[UserT = Any](BaseModel)"
    fields = {field["name"]: field for field in token["fields"]}
    assert fields["access_token"]["default"] is None, "required"
    assert fields["expires_at"] == {
        "name": "expires_at",
        "type": "UtcDateTime | None",
        "default": "None",
        "doc": fields["expires_at"]["doc"],
    }
    assert fields["expires_at"]["doc"].startswith("When the access token ends")

    profile = {field["name"]: field for field in members["eifi1_server_kit.auth", "ProfileUpdate"]["fields"]}
    assert profile["offered_locales"]["type"] == "ClassVar[Sequence[str] | None]", "the knob is listed"

    budget = members["eifi1_server_kit.auth", "Budget"]
    assert budget["signature"] == "@dataclass(frozen=True, slots=True) class Budget"
    assert [field["name"] for field in budget["fields"]] == ["max_hits", "window_seconds"]

    gate = members["eifi1_server_kit.demo", "DemoGate"]
    methods = {method["name"]: method["signature"] for method in gate["methods"]}
    assert methods["admit"].startswith("async admit(ip: str, *, reap: DemoReaper,")
    assert methods["settings"] == "@property settings -> DemoSettings"
    assert methods["__init__"].startswith("__init__(settings: DemoSettings, *, reap_limit: int = REAP_PER_START")

    assert members["eifi1_server_kit.mail", "Mailer"]["kind"] == "protocol"
    ttl = members["eifi1_server_kit.auth", "RESET_TTL"]
    assert ttl["kind"] == "constant" and ttl["signature"] == "RESET_TTL = timedelta(hours=1)"
    assert ttl["doc"].startswith("A password-reset link")
    # 0.7's billing: the port, the Paddle client, the notices; generic named tuples keep their
    # parameters, a bound and a default included (0.7.1's row).
    assert members["eifi1_server_kit.billing", "BillingProviderClient"]["kind"] == "protocol"
    assert members["eifi1_server_kit.billing", "PaddleError"]["signature"] == "class PaddleError(BillingError)"
    owed = members["eifi1_server_kit.billing", "OwedNotice"]
    assert owed["signature"] == "class OwedNotice[PayerT, RowT: SubscriptionRow = SubscriptionRow](NamedTuple)"
    assert [field["name"] for field in owed["fields"]] == ["payer", "kind", "ends_at", "days_left", "row"]
    assert members["eifi1_server_kit.billing", "PortalTarget"]["signature"].startswith("PortalTarget = Literal[")
    # A constant re-exported from another module is found where it is assigned.
    assert members["eifi1_server_kit.user_admin", "LIKE_ESCAPE"]["signature"] == 'LIKE_ESCAPE = "\\\\"'
    # 0.21: a plain literal carries its value, for a TypeScript copy (keksdose's roster pager).
    assert members["eifi1_server_kit.user_admin", "DEFAULT_PAGE_SIZE"]["value"] == 25
    assert members["eifi1_server_kit.user_admin", "MAX_PAGE_SIZE"]["value"] == 200
    assert members["eifi1_server_kit.user_admin", "LIKE_ESCAPE"]["value"] == "\\"
    assert members["eifi1_server_kit.auth", "TOTP_STEP_CLAIM"]["value"] == "totp_step"
    assert members["eifi1_server_kit.settings", "MIN_SECRET_LENGTH"]["value"] == 32
    assert "value" not in ttl, "a timedelta is described by its signature"
    assert "value" not in members["eifi1_server_kit.auth", "EMAIL_CHANGE_TOKEN_KIND"], "an enum member by its enum"
    assert "value" not in members["eifi1_server_kit.auth", "TEXT_SIZES"]
    # 0.9's layer 2: a `type` statement is found too, and a generic dataclass keeps its parameter.
    clock = members["eifi1_server_kit.feedback", "Clock"]
    assert clock["kind"] == "constant" and clock["signature"] == "type Clock = Callable[[], datetime]"
    assert members["eifi1_server_kit.feedback", "FeedbackRepository"]["kind"] == "protocol"
    deps = members["eifi1_server_kit.feedback.router", "FeedbackDeps"]
    assert (
        deps["signature"] == "@dataclass(frozen=True, slots=True, kw_only=True) class FeedbackDeps[RowT: FeedbackRow]"
    )
    assert [field["name"] for field in deps["fields"]][:6] == [
        "actor",
        "repository",
        "storage",
        "demo_guard",
        "admin_guard",
        "policy",
    ]
    # 0.16's sync scopes: the port is a protocol, the rule a frozen dataclass.
    assert members["eifi1_server_kit.sync", "ScopeRows"]["kind"] == "protocol"
    rule = members["eifi1_server_kit.sync", "EntityRule"]
    assert rule["signature"] == "@dataclass(frozen=True, slots=True) class EntityRule"
    assert members["eifi1_server_kit.sync", "sort_changes"]["signature"] == (
        "async sort_changes(scope: SyncScope, changes: Sequence[Change], rows: ScopeRows) -> SortedChanges"
    )
    # 0.26's object store: the port is a protocol, each backend a class whose methods are its
    # own, the purge a coroutine, the key's limits plain numbers.
    store = members["eifi1_server_kit.objects", "ObjectStore"]
    assert store["kind"] == "protocol"
    assert {method["name"]: method["signature"] for method in store["methods"]}["save"] == (
        "async save(key: str, data: bytes, *, content_type: str | None = None) -> None"
    )
    gcs = {
        method["name"]: method["signature"]
        for method in members["eifi1_server_kit.objects", "GcsObjectStore"]["methods"]
    }
    assert gcs["__init__"] == "__init__(bucket: str, *, client: Client | None = None) -> None"
    assert members["eifi1_server_kit.objects", "purge_objects"]["signature"] == (
        "async purge_objects(store: ObjectStore, keys: Iterable[str], *, reason: str, "
        "concurrency: int = PURGE_CONCURRENCY, spare_written_within: timedelta | None = PURGE_SPARE_RECENT, "
        "now: datetime | None = None, object_key: Callable[[str], str] | None = None) -> list[str]"
    )
    assert members["eifi1_server_kit.objects", "MAX_KEY_BYTES"]["value"] == 1024
    assert members["eifi1_server_kit.objects", "ObjectNotFoundError"]["signature"] == (
        "class ObjectNotFoundError(ObjectStoreError, FileNotFoundError)"
    )


def test_nothing_machine_specific_reaches_the_file(exporter: ModuleType, data: dict[str, Any]) -> None:
    text = exporter.render(data)
    assert not re.search(r" at 0x[0-9a-fA-F]+", text), "no memory address"
    assert str(ROOT) not in text and "/home/" not in text, "no path"
    assert exporter.render(exporter.build()) == text, "the same on every run"


def test_the_sample_mails_are_synthetic_and_in_both_locales(data: dict[str, Any]) -> None:
    mails = data["mails"]
    assert {(mail["id"], mail["locale"]) for mail in mails} == {
        (mail_id, locale) for mail_id in ("password-reset", "email-change", "notice") for locale in ("en", "de-CH")
    }
    for mail in mails:
        html = mail["html"]
        assert html.startswith(f'<!doctype html><html lang="{mail["locale"]}">'), mail["id"]
        assert f"<title>{mail['subject']}</title>" in html
        assert "{" not in html, "every placeholder filled"
        assert set(re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", html)) <= {"example.com"}, "on example.com only"
        assert set(re.findall(r'href="https://([^/"]+)', html)) == {"garden.example.com"}
    subjects = {mail["subject"] for mail in mails}
    assert {"Reset your password", "Confirm your new address", "Passwort zurücksetzen"} <= subjects


def test_a_sample_mails_parts_are_what_its_layout_took(data: dict[str, Any]) -> None:
    # The showcase's designer lays the parts out again under a brand: they must be the words
    # exactly, placeholders filled, in the language the row is written in.
    for mail in data["mails"]:
        html, _text = render_message(subject=mail["subject"], **mail["parts"])
        assert html == mail["html"], (mail["id"], mail["locale"])


def _brand(fields: dict[str, Any]) -> MailBrand:
    logo = fields["logo"]
    return MailBrand(
        name=fields["name"],
        colour=fields["colour"],
        on_colour=fields["on_colour"],
        logo=None if logo is None else MailLogo(**logo),
        font=fields["font"],
        button_radius=fields["button_radius"],
        address=fields["address"],
        links={lang: [MailLink(**item) for item in row] for lang, row in fields["links"].items()},
    )


def test_the_branded_samples_carry_their_whole_brand(data: dict[str, Any]) -> None:
    # The brand's JSON rebuilds the brand: a field the export forgot would render differently.
    parts = {(mail["id"], mail["locale"]): mail for mail in data["mails"]}
    branded = data["branded_mails"]
    for sample in branded:
        mail = parts[sample["id"], sample["locale"]]
        html, _text = render_message(subject=mail["subject"], **mail["parts"], brand=_brand(sample["brand"]))
        assert html == sample["html"], (sample["id"], sample["locale"])
    # Both branches of the layout: a logo, an address and links, and a name alone.
    assert any(sample["brand"]["logo"] and sample["brand"]["links"] for sample in branded)
    assert any(sample["brand"]["logo"] is None and not sample["brand"]["address"] for sample in branded)
    # A footer link in each sample's own language: de-CH finds the de row.
    german = next(s for s in branded if s["locale"] == "de-CH" and s["brand"]["links"])
    assert ">Impressum</a>" in german["html"] and ">Imprint</a>" not in german["html"]
    for sample in branded:
        assert set(re.findall(r'(?:href|src)="https://([^/"]+)', sample["html"])) <= {"garden.example.com"}


def test_main_writes_the_file(exporter: ModuleType, data: dict[str, Any], tmp_path: Path, capsys: Any) -> None:
    out = tmp_path / "dist" / "server-kit-api.json"
    assert exporter.main(["--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == data
    assert f"{len(exporter.MODULES)} modules" in capsys.readouterr().out
    assert exporter.DEFAULT_OUT == ROOT / "dist" / "server-kit-api.json"
