"""The transport from the app's settings (0.34, round B of the kit inventory): ``MailSettings``,
``SettingsMailer``, ``mail_backend``, ``reply_to_address`` — Kurvenschmiede's ``mailer()``,
keksdose's ``send_email``, kastlan's ``account_mailer`` and Staunlabor's ``mailer_for`` as one."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import httpx
import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from eifi1_server_kit.mail import (
    CONSOLE_REFUSED,
    ConsoleMailer,
    MailMessage,
    MailSettings,
    ResendClient,
    SettingsMailer,
    UnsentMailer,
    mail_backend,
    reply_to_address,
)

MESSAGE = MailMessage(subject="Your link", text="Open https://example.org/reset?token=abc")
DEMO = "demo+0123456789abcdef0123456789abcdef@demo.kurvenschmiede.app"


class Settings(BaseSettings, MailSettings):
    """An app's settings, inheriting the four names."""

    model_config = SettingsConfigDict(env_prefix="KURVENSCHMIEDE_")
    email_from: str = "Kurvenschmiede <noreply@kurvenschmiede.app>"


@dataclass
class PlainSettings:
    """An app whose key is a plain ``str`` (Kurvenschmiede's ``resend_api_key: str = ""``)."""

    email_backend: str = "resend"
    resend_api_key: str = "re_plain"
    email_from: str = "Keksdose <noreply@keksdose.app>"
    email_reply_to: str = ""


class Resend:
    """Resend's endpoint: every request it took."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"id": "sent"})


def test_only_resend_named_is_resend() -> None:
    assert mail_backend("resend") == "resend"
    assert mail_backend("  ReSend ") == "resend"
    for other in ("console", "smtp", "resnd", "", None):
        assert mail_backend(other) == "console"


def test_the_reply_goes_to_the_setting_else_support_on_the_senders_domain() -> None:
    assert reply_to_address(MailSettings(email_reply_to=" help@example.org ")) == "help@example.org"
    assert reply_to_address(MailSettings(email_from="App <noreply@example.org>")) == "support@example.org"
    assert reply_to_address(MailSettings(email_from="nobody")) is None
    assert reply_to_address(MailSettings()) is None


def test_the_app_reads_its_own_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KURVENSCHMIEDE_EMAIL_BACKEND", "resend")
    monkeypatch.setenv("KURVENSCHMIEDE_RESEND_API_KEY", "re_secret")
    settings = Settings()
    assert settings.email_backend == "resend"
    assert isinstance(settings.resend_api_key, SecretStr)
    assert "re_secret" not in repr(settings)
    assert settings.email_from == "Kurvenschmiede <noreply@kurvenschmiede.app>"


async def test_the_console_logs_the_kind_only_by_default(caplog: pytest.LogCaptureFixture) -> None:
    mailer = SettingsMailer(MailSettings())
    assert isinstance(mailer.transport(), ConsoleMailer)
    assert mailer.backend == "console" and mailer.backend_name == "console"
    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.mail"):
        assert await mailer.send("ada@example.org", MESSAGE, kind="password_reset") is True
    assert "password_reset" in caplog.text
    assert "ada@example.org" not in caplog.text and "token=abc" not in caplog.text


async def test_a_laptop_shows_the_content_on_its_own_logger(caplog: pytest.LogCaptureFixture) -> None:
    log = logging.getLogger("app.email")
    mailer = SettingsMailer(MailSettings(), show_content=True, log=log, console_level=logging.INFO)
    with caplog.at_level(logging.INFO, logger="app.email"):
        assert await mailer.send("ada@example.org", MESSAGE, kind="verification") is True
    assert "token=abc" in caplog.text and "ada@example.org" in caplog.text


async def test_resend_sends_from_the_settings_with_the_reply_to() -> None:
    resend = Resend()
    async with httpx.AsyncClient(transport=httpx.MockTransport(resend)) as client:
        mailer = SettingsMailer(
            MailSettings(
                email_backend="resend", resend_api_key=SecretStr("re_key"), email_from="App <noreply@example.org>"
            ),
            client=client,
        )
        assert isinstance(mailer.transport(), ResendClient)
        assert mailer.backend == "resend" and mailer.backend_name == "resend"
        assert mailer.reply_to == "support@example.org"
        assert await mailer.send("ada@example.org", MESSAGE, kind="verification") is True
    (request,) = resend.requests
    assert request.headers["Authorization"] == "Bearer re_key"
    body = json.loads(request.content)
    assert body["from"] == "App <noreply@example.org>" and body["reply_to"] == ["support@example.org"]


async def test_a_plain_string_key_is_read_too() -> None:
    resend = Resend()
    async with httpx.AsyncClient(transport=httpx.MockTransport(resend)) as client:
        mailer = SettingsMailer(PlainSettings(), client=client)
        assert await mailer.send("ada@example.org", MESSAGE) is True
    assert resend.requests[0].headers["Authorization"] == "Bearer re_plain"


@pytest.mark.parametrize(
    ("settings", "missing"),
    [
        (MailSettings(email_backend="resend", email_from="App <noreply@example.org>"), "resend_api_key"),
        (MailSettings(email_backend="resend", resend_api_key=SecretStr("  "), email_from="x@y.org"), "resend_api_key"),
        (MailSettings(email_backend="resend", resend_api_key=SecretStr("re_key")), "email_from"),
    ],
)
async def test_resend_without_its_settings_fails_every_mail_by_its_kind(
    settings: MailSettings, missing: str, caplog: pytest.LogCaptureFixture
) -> None:
    mailer = SettingsMailer(settings)
    assert isinstance(mailer.transport(), UnsentMailer)
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.mail"):
        assert await mailer.send("ada@example.org", MESSAGE, kind="invitation") is False
    assert f"{missing} is empty; the invitation mail was not sent" in caplog.text
    assert "ada@example.org" not in caplog.text


async def test_a_deployment_may_refuse_the_console(caplog: pytest.LogCaptureFixture) -> None:
    mailer = SettingsMailer(MailSettings(), refuse_console=True, show_content=True)
    assert mailer.backend == "console" and mailer.backend_name == CONSOLE_REFUSED
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.mail"):
        assert await mailer.send("ada@example.org", MESSAGE, kind="feedback_published") is False
    assert "the feedback_published mail was not sent" in caplog.text and "token=abc" not in caplog.text
    resending = SettingsMailer(
        MailSettings(email_backend="resend", resend_api_key=SecretStr("k"), email_from="a@b.org"), refuse_console=True
    )
    assert resending.backend_name == "resend"


async def test_the_settings_are_read_at_every_send_and_the_transport_built_once_per_configuration() -> None:
    current = MailSettings()
    mailer = SettingsMailer(lambda: current)
    first = mailer.transport()
    assert mailer.transport() is first
    current = MailSettings(email_backend="resend", resend_api_key=SecretStr("re_key"), email_from="a@example.org")
    switched = mailer.transport()
    assert isinstance(switched, ResendClient) and mailer.transport() is switched
    current = MailSettings(email_backend="resend", resend_api_key=SecretStr("re_other"), email_from="a@example.org")
    assert mailer.transport() is not switched


async def test_a_demo_address_is_skipped_as_sent(caplog: pytest.LogCaptureFixture) -> None:
    unsent = SettingsMailer(MailSettings(email_backend="resend"))
    with caplog.at_level(logging.DEBUG):
        assert await unsent.send(DEMO, MESSAGE, kind="password_reset") is True
    assert caplog.text == ""
    assert await unsent.send(DEMO.upper(), MESSAGE) is True
    assert await SettingsMailer(MailSettings(email_backend="resend"), skip_demo=False).send(DEMO, MESSAGE) is False


async def test_the_demo_domain_narrows_the_skip() -> None:
    mine = SettingsMailer(MailSettings(email_backend="resend"), demo_domain="keksdose.app")
    assert await mine.send(DEMO, MESSAGE) is False
    assert await mine.send(DEMO.replace("kurvenschmiede", "keksdose"), MESSAGE) is True
