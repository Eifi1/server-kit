"""Outbound account mail: the words per language, one layout, two transports.

``docs/auth-harmonization.md`` §8 in ``Eifi1/ui-kit``. Lifted from keksdose
``backend/keksdose/infrastructure/email.py`` and ``domain/server_text.py`` and from
Kurvenschmiede ``infrastructure/email.py`` (``MailText``), which agree on everything
here; kastlan built its own on the same shape.

* **The words are the app's.** A mail's texts are a table per language of
  :class:`MailText` rows — the subject and the five parts :func:`render_message` lays
  out — and :func:`pick` chooses the row for the recipient's locale. Which mails exist
  and what they say stays in each app (§8 "App-side: the texts of the mails").
* **One layout, escaped at the boundary** (:func:`render_message`): a greeting is built
  from a person's name, and a name is free text, so an account called
  ``<a href="…">Reset here</a>`` must not put that anchor into the app's own mail.
* **A whole HTML document**, with the language and a title: Outlook junked a fully
  authenticated Kurvenschmiede reset mail (SCL 5 — a new domain on shared sending IPs),
  and a bare fragment with no ``<html lang>`` and no ``<title>`` is one more mark against
  a mail. :func:`render_mail` picks the row AND its language in one call.
* **A ``Reply-To``** (:class:`ResendClient`'s ``reply_to``): the mails come from a
  ``noreply@`` address, and a reply must reach a person. Each app's ``*_EMAIL_REPLY_TO``
  setting defaults to ``support@<its domain>`` (:func:`support_address`), which
  Cloudflare Email Routing forwards on all three domains.
* **Two transports behind one protocol** (:class:`Mailer`): :class:`ResendClient` for
  production — the ``mail`` extra (``eifi1-server-kit[mail]``, httpx) — and
  :class:`ConsoleMailer` for a fresh checkout, which logs the message, link and all.
  **Sending never raises**: a sign-up must not fail because a provider is down, and every
  link can be asked for again. ``send`` answers whether the mail went; the caller decides
  who is told.
* **A word for every mail** — the ``kind`` it is sent and logged under, which an
  operator greps three apps' logs for: a mail with a one-time link by its token's
  :class:`~eifi1_server_kit.auth.OneTimeTokenKind`, billing's notices by
  :class:`~eifi1_server_kit.billing.BillingNoticeKind`, and the account notices with no
  token by :class:`AccountNoticeKind`.

* **A notification mail** (``docs/notifications-harmonization.md`` §3.6) is sent under its
  notification type's id and carries RFC 8058's one-click unsubscribe:
  :func:`list_unsubscribe_headers` on :attr:`MailMessage.headers`, and a footer line
  linking the app's unsubscribe page (:class:`MailUnsubscribe`, which
  :func:`render_mail` lays out and turns into the headers). Account mail and billing's
  notices carry none: the recipient asked for them, and has no switch to turn them off.
  One a job sends is owed until it went (§9.4): it carries
  :attr:`MailMessage.idempotency_key` from
  :meth:`~eifi1_server_kit.notifications.MailMarker.idempotency_key`, so two runs on one
  day send it once.
* **The admin's test mail** (``docs/admin-harmonization.md`` §9.2, 0.15):
  :func:`test_mail_message` in seven languages, sent under :data:`MAIL_TEST_KIND`
  through the app's own send, awaited inline (never an after-commit hook), and answered
  as :class:`MailTestResult`; :data:`MAIL_TEST_LIMIT` for the app's limiter. No router:
  each app's route is a few lines over its own transport.
* **The transport from the settings** (0.34, round B of the kit inventory):
  :class:`MailSettings` for the app's settings to inherit (``email_backend``,
  ``resend_api_key``, ``email_from``, ``email_reply_to``) and :class:`SettingsMailer`, the
  one :class:`Mailer` built from them — Kurvenschmiede's ``mailer()``, keksdose's
  ``send_email``, kastlan's ``account_mailer`` and Staunlabor's ``mailer_for`` as one: only
  ``resend`` named sends, a missing key or sender fails each mail with one log line by its
  kind, a demo address is skipped as sent, and a deployment may refuse the console.
* **The sender's brand** (0.39): :class:`MailBrand` — the logo, the brand colour and the
  button's text on it, the font, the button's corners and a footer with the company's
  address and links — given once at startup (:func:`use_mail_brand`) lays every mail out
  as a branded card: the kit's own (sign-in links, the admin's test mail, the legal
  notices) and the app's. Without one, every mail is the plain layout it always was, to
  the byte.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from html import escape
from typing import TYPE_CHECKING, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

from eifi1_server_kit.auth.limits import Budget

if TYPE_CHECKING:
    import httpx

__all__ = [
    "CONSOLE_REFUSED",
    "FALLBACK_LOCALES",
    "MAIL_TEST_KIND",
    "MAIL_TEST_LIMIT",
    "RESEND_ENDPOINT",
    "SUPPORT_LOCAL_PART",
    "TIMEOUT_SECONDS",
    "AccountNoticeKind",
    "ConsoleMailer",
    "HtmlMailMessage",
    "MailBackend",
    "MailBrand",
    "MailConfig",
    "MailLink",
    "MailLogo",
    "MailMessage",
    "MailSettings",
    "MailTestResult",
    "MailText",
    "MailUnsubscribe",
    "Mailer",
    "ResendClient",
    "SettingsMailer",
    "UnsentMailer",
    "list_unsubscribe_headers",
    "mail_backend",
    "mail_brand",
    "pick",
    "pick_entry",
    "render_mail",
    "render_message",
    "reply_to_address",
    "support_address",
    "test_mail_message",
    "use_mail_brand",
]

logger = logging.getLogger("eifi1_server_kit.mail")

#: Resend's send endpoint (keksdose, Kurvenschmiede, kastlan).
RESEND_ENDPOINT = "https://api.resend.com/emails"
#: Per attempt (keksdose ``TIMEOUT_SECONDS``).
TIMEOUT_SECONDS = 10.0
#: Where :func:`pick` goes when the recipient's language has no row: the UI's German —
#: the apps' home language and the kit's fallback (i18n H7) — then English.
FALLBACK_LOCALES: tuple[str, ...] = ("de-CH", "de", "en")
#: The local part :func:`support_address` puts on the sender's domain.
SUPPORT_LOCAL_PART = "support"

#: A language tag as ``<html lang>`` takes it (BCP 47's shape: ``de-CH``, ``en``,
#: ``zh-Hans``) — checked, because it is written into an attribute.
_LANG_TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
#: What joins the words of the plain text's link lines to their link (``{cta}{sep}{link}``),
#: per language (0.23): French sets a no-break space (U+00A0) before the colon, as ui-kit's
#: French catalogue does (``Mixte\u00a0:``); Chinese, simplified or traditional, the
#: full-width colon (U+FF1A), which carries its own spacing, so no space on either side
#: (``阅读新条款：https://…``). Every other language: ``: ``.
_LINK_SEPARATORS: Mapping[str, str] = {"fr": "\u00a0: ", "zh": "\uff1a"}
_LINK_SEPARATOR = ": "
#: A header's name: printable ASCII but the colon (RFC 5322 ``ftext``).
_HEADER_NAME = re.compile(r"[!-9;-~]+")
#: RFC 8058's second header: the body a mail client POSTs to the first one's URL.
_ONE_CLICK = "List-Unsubscribe=One-Click"
#: An ``Idempotency-Key``: 1–256 characters (Resend's range; outside it is a 400
#: ``invalid_idempotency_key``), printable ASCII with no space — one HTTP header value.
_IDEMPOTENCY_KEY = re.compile(r"[!-~]{1,256}")
#: What a Resend error ``name`` looks like (``validation_error``): only such a word is logged.
_ERROR_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
#: A brand colour as :class:`MailBrand` takes it: ``#rrggbb``, the one form every mail
#: client reads in an inline style.
_HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
#: A CSS font stack (``"Frutiger", Arial, sans-serif``): names, commas, quotes, hyphens.
#: Nothing that ends the declaration or the attribute it is written into.
_FONT_STACK = re.compile(r"[A-Za-z0-9 ,'\"\-]{1,200}")
#: The plain layout's footer (``#64748b`` on white is 4.76:1).
_PLAIN_SMALL = "color:#64748b;font-size:12px"
#: The branded card's colours, fixed so the text's contrast is the kit's to keep: the body
#: text (14.7:1 on white), the footer (4.76:1) and the canvas around the card.
_BRANDED_INK = "#1f2937"
_BRANDED_MUTED = "#64748b"
_BRANDED_CANVAS = "#f4f4f5"
#: The card is 600 px wide with 32 px on each side: a logo is at most this wide.
_LOGO_MAX_WIDTH = 536
#: WCAG's minimum for normal text, which the button's label is (1.4.3).
_TEXT_CONTRAST = 4.5


def _language(tag: str) -> str:
    return tag.split("-", 1)[0]


def pick_entry[T](
    locale: str | None, texts: Mapping[str, T], *, fallback: Sequence[str] = FALLBACK_LOCALES
) -> tuple[str, T]:
    """``(key, row)``: the row :func:`pick` chooses and the key it is under in ``texts``,
    as written there — the language the mail is actually written in, which is not the
    recipient's when the chain fell back. :func:`render_mail` puts it in ``<html lang>``."""
    by_tag = {key.strip().lower().replace("_", "-"): (key, value) for key, value in texts.items()}
    by_language: dict[str, tuple[str, T]] = {}
    for tag, entry in by_tag.items():
        by_language.setdefault(_language(tag), entry)
    requested = (locale or "").strip().lower().replace("_", "-")
    chain = [requested, _language(requested)] if requested else []
    chain += [tag.lower() for tag in fallback]
    for tag in chain:
        if tag in by_tag:
            return by_tag[tag]
        if "-" not in tag and tag in by_language:
            return by_language[tag]
    raise KeyError(f"no text for {locale!r} nor any of {', '.join(fallback)}; have {', '.join(texts)}")


def pick[T](locale: str | None, texts: Mapping[str, T], *, fallback: Sequence[str] = FALLBACK_LOCALES) -> T:
    """The row of ``texts`` for ``locale``, through a fallback chain (keksdose
    ``server_text.pick``, Kurvenschmiede ``languages.language_of``).

    ``texts`` may be keyed by full tags (Kurvenschmiede: ``de-CH``, ``en``, …) or by bare
    languages (keksdose: ``de``, ``en``, …); case does not matter. The chain: the exact
    tag, then its language (``fr-CH`` → ``fr``, and ``de`` finds a ``de-CH`` row), then
    ``fallback`` — ``de-CH`` → ``de`` → ``en`` — so an unknown or missing locale reads
    German, as it does on every other surface. A table with none of them is a
    :class:`KeyError`: a programming error a unit test that renders every row catches.
    :func:`pick_entry` also answers the key it chose.
    """
    return pick_entry(locale, texts, fallback=fallback)[1]


def _lang_attribute(lang: str) -> str:
    tag = lang.strip().replace("_", "-")
    if not _LANG_TAG.match(tag):
        raise ValueError(f"a mail's language is a tag like 'de-CH' or 'en': {lang[:20]!r}")
    return tag


def _check_link(link: str, what: str) -> None:
    if not link.startswith(("https://", "http://")):
        raise ValueError(f"{what} is http(s): {link[:40]!r}")


def list_unsubscribe_headers(url: str) -> dict[str, str]:
    """RFC 8058's two headers for a notification mail (notifications §3.6)::

        List-Unsubscribe: <https://app.example/api/v1/notifications/unsubscribe/v1.…>
        List-Unsubscribe-Post: List-Unsubscribe=One-Click

    ``url`` is the app's ``POST /notifications/unsubscribe/{token}``, which a mail client
    calls with no cookie and no page in between. A :class:`ValueError` unless it is
    ``https://`` (RFC 8058 takes nothing else) in printable ASCII with no space, ``<``,
    ``>`` or ``,`` — anything that would end the header's ``<…>``.
    """
    if (
        not url.startswith("https://")
        or not url.isascii()
        or not url.isprintable()
        or any(char.isspace() or char in "<>," for char in url)
    ):
        raise ValueError(f"a List-Unsubscribe URL is https:// with no space, <, > or ,: {url[:60]!r}")
    return {"List-Unsubscribe": f"<{url}>", "List-Unsubscribe-Post": _ONE_CLICK}


@dataclass(frozen=True, slots=True)
class MailUnsubscribe:
    """A notification mail's way out (notifications §3.6), for :func:`render_mail`.

    ``label`` is the footer line, in the recipient's language: why the mail came and what
    the link does ("You get this because e-mails about shared projects are on. Stop
    them"). ``page`` is the app's signed-out ``/unsubscribe?token=…`` page, which offers
    "Stop these e-mails" and "Stop all"; ``one_click`` the ``POST
    /notifications/unsubscribe/{token}`` URL for :func:`list_unsubscribe_headers`, or
    ``None`` where the app's base URL isn't https (a development server): RFC 8058 takes
    https only, so such a mail has the footer line and no headers. A :class:`ValueError`
    for a ``page`` that isn't http(s) or a ``one_click`` that isn't https.
    """

    label: str
    page: str
    one_click: str | None

    def __post_init__(self) -> None:
        _check_link(self.page, "an unsubscribe page")
        if self.one_click is not None:
            list_unsubscribe_headers(self.one_click)  # refused here, not at the send

    @property
    def headers(self) -> dict[str, str] | None:
        """:func:`list_unsubscribe_headers` for :attr:`one_click`, or ``None``."""
        return None if self.one_click is None else list_unsubscribe_headers(self.one_click)


def _linear(channel: int) -> float:
    value = channel / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _luminance(colour: str) -> float:
    red, green, blue = (_linear(int(colour[index : index + 2], 16)) for index in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: str, second: str) -> float:
    """WCAG 2's contrast ratio of two ``#rrggbb`` colours."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _check_colour(value: str, what: str) -> str:
    if not _HEX_COLOUR.fullmatch(value):
        raise ValueError(f"{what} is a colour as #rrggbb: {value[:20]!r}")
    return value.lower()


@dataclass(frozen=True, slots=True)
class MailLogo:
    """The logo at the top of a branded mail (:class:`MailBrand`).

    ``url`` is an ``https://`` image the app serves itself, a PNG or a JPEG: Gmail and
    Outlook show no SVG, and a client that loads remote images only over https shows no
    ``http://`` one. ``width`` and ``height`` are its size in CSS pixels as the mail draws
    it, at most 536 wide (the card's content): Outlook draws an image without them at its
    file's size. Serve it at twice that size for a sharp logo on a high-density screen.

    A logo on a transparent background can vanish in a client that darkens mail on its
    own (Outlook's dark mode, Gmail's app): give the image its own background.
    """

    url: str
    width: int
    height: int

    def __post_init__(self) -> None:
        if not self.url.startswith("https://") or any(char.isspace() for char in self.url):
            raise ValueError(f"a mail's logo is an https:// URL with no space: {self.url[:60]!r}")
        if not 1 <= self.width <= _LOGO_MAX_WIDTH:
            raise ValueError(f"a mail's logo is 1 to {_LOGO_MAX_WIDTH} pixels wide: {self.width}")
        if not 1 <= self.height <= _LOGO_MAX_WIDTH:
            raise ValueError(f"a mail's logo is 1 to {_LOGO_MAX_WIDTH} pixels high: {self.height}")


@dataclass(frozen=True, slots=True)
class MailLink:
    """One link in a branded mail's footer (:attr:`MailBrand.links`): the imprint, the
    privacy policy. ``label`` in the table's language, ``url`` http(s)."""

    label: str
    url: str

    def __post_init__(self) -> None:
        _check_link(self.url, "a footer link")


@dataclass(frozen=True, slots=True)
class MailBrand:
    """How a company's mail looks (0.39), for :func:`use_mail_brand` or a ``brand=``.

    The layout is a card on a light grey canvas, 600 px wide: a rule in ``colour`` along
    its top, the logo (or ``name`` in bold), the greeting and the paragraph, the action as
    a button filled with ``colour`` and labelled in ``on_colour``, and a footer with the
    mail's own last line, its unsubscribe line, the company's ``address`` and its
    ``links``. The plain text gets the footer's address and links too.

    * ``name`` — the company or product, the logo's ``alt`` text.
    * ``colour`` and ``on_colour`` — ``#rrggbb``. The button's label must read on its fill:
      under 4.5:1 is a :class:`ValueError` naming the ratio. A brand colour too light for
      white text takes a dark ``on_colour``, or the darker shade the app's palette already
      uses for its own buttons (ui-kit's ``--brand`` and ``--brand-contrast``).
    * ``font`` — a CSS font stack. A mail client has only the fonts installed on the
      reader's device, so a corporate typeface comes first and a common one after it.
    * ``button_radius`` — the button's corners in pixels, 0 to 24; Outlook on Windows
      draws them square whatever this is.
    * ``address`` — the footer's lines as written, one per line: the company's legal name,
      its street, its register.
    * ``links`` — a table per language like a mail's texts (``{"de-CH": (MailLink(…), …),
      "en": …}``), picked for the mail's language with :func:`pick_entry`'s fallback; it
      must hold ``de-CH``, ``de`` or ``en``, so every mail finds a row.

    Only ``name`` and ``colour`` are needed. The body text, the footer and the canvas keep
    the kit's colours, so their contrast does not depend on the brand. Every value is
    escaped where it is written, a URL as an attribute.
    """

    name: str
    colour: str
    on_colour: str = "#ffffff"
    logo: MailLogo | None = None
    font: str = "Arial, Helvetica, sans-serif"
    button_radius: int = 4
    address: Sequence[str] = ()
    links: Mapping[str, Sequence[MailLink]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("a mail's brand has a name")
        colour = _check_colour(self.colour, "the brand's colour")
        on_colour = _check_colour(self.on_colour, "the colour on the brand's colour")
        ratio = _contrast(colour, on_colour)
        if ratio < _TEXT_CONTRAST:
            raise ValueError(
                f"the button's label ({on_colour}) on the brand's colour ({colour}) is {ratio:.2f}:1;"
                f" a label needs {_TEXT_CONTRAST}:1"
            )
        if not _FONT_STACK.fullmatch(self.font):
            raise ValueError(f"a mail's font is a CSS font stack of names and commas: {self.font[:40]!r}")
        if not 0 <= self.button_radius <= 24:
            raise ValueError(f"a mail button's corners are 0 to 24 pixels: {self.button_radius}")
        links = {key: tuple(row) for key, row in self.links.items()}
        if links:
            pick_entry(None, links)  # a KeyError now, not when a mail in another language is sent
        object.__setattr__(self, "colour", colour)
        object.__setattr__(self, "on_colour", on_colour)
        object.__setattr__(self, "address", tuple(self.address))
        object.__setattr__(self, "links", links)

    def _links_for(self, lang: str) -> tuple[MailLink, ...]:
        return tuple(pick_entry(lang, self.links)[1]) if self.links else ()


_brand: MailBrand | None = None


def use_mail_brand(brand: MailBrand | None) -> None:
    """Lay every mail out with ``brand`` from now on (0.39), once at the app's startup::

        use_mail_brand(MailBrand(name="Acme", colour="#0b5cad", logo=MailLogo(url, 160, 40)))

    It reaches the mails the kit sends itself (the sign-in links, the admin's test mail,
    the legal notices) as well as the app's own :func:`render_mail`. A ``brand=`` on a call
    wins over it; ``None`` goes back to the plain layout."""
    global _brand  # one brand per process, as one app runs in one
    _brand = brand


def mail_brand() -> MailBrand | None:
    """The brand :func:`use_mail_brand` set, or ``None``."""
    return _brand


def _plain_document(
    *,
    subject: str,
    tag: str,
    intro: str,
    body: str,
    action: tuple[str, str] | None,
    outro: str,
    unsubscribe: MailUnsubscribe | None,
) -> str:
    content = f"<p>{escape(intro)}</p><p>{escape(body)}</p>"
    if action is not None:
        cta, link = action
        content += f'<p><a href="{escape(link, quote=True)}">{escape(cta)}</a></p>'
    content += f'<p style="{_PLAIN_SMALL}">{escape(outro)}</p>'
    if unsubscribe is not None:
        content += (
            f'<p style="{_PLAIN_SMALL}">'
            f'<a href="{escape(unsubscribe.page, quote=True)}">{escape(unsubscribe.label)}</a></p>'
        )
    return (
        f'<!doctype html><html lang="{escape(tag, quote=True)}">'
        f'<head><meta charset="utf-8"><title>{escape(subject)}</title></head>'
        f"<body>{content}</body></html>"
    )


def _branded_document(
    brand: MailBrand,
    *,
    subject: str,
    tag: str,
    intro: str,
    body: str,
    action: tuple[str, str] | None,
    outro: str,
    unsubscribe: MailUnsubscribe | None,
) -> str:
    font = escape(brand.font, quote=True)
    if brand.logo is not None:
        head = (
            f'<img src="{escape(brand.logo.url, quote=True)}" width="{brand.logo.width}"'
            f' height="{brand.logo.height}" alt="{escape(brand.name, quote=True)}"'
            ' style="display:block;border:0;outline:none;text-decoration:none">'
        )
    else:
        head = (
            f'<span style="font-family:{font};font-size:20px;font-weight:700;color:{_BRANDED_INK}">'
            f"{escape(brand.name)}</span>"
        )
    button = ""
    if action is not None:
        cta, link = action
        corners = f"border-radius:{brand.button_radius}px"
        button = (
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td style="background:{brand.colour};{corners}">'
            f'<a href="{escape(link, quote=True)}" style="display:inline-block;padding:12px 24px;'
            f"font-family:{font};font-size:16px;font-weight:600;line-height:1.25;"
            f'color:{brand.on_colour};text-decoration:none;{corners}">{escape(cta)}</a>'
            "</td></tr></table>"
        )
    small = f"margin:0 0 8px;font-family:{font};font-size:12px;line-height:1.5;color:{_BRANDED_MUTED}"
    link_style = f"color:{_BRANDED_MUTED}"
    footer = f'<p style="{small}">{escape(outro)}</p>'
    if unsubscribe is not None:
        footer += (
            f'<p style="{small}"><a href="{escape(unsubscribe.page, quote=True)}" style="{link_style}">'
            f"{escape(unsubscribe.label)}</a></p>"
        )
    if brand.address:
        footer += f'<p style="{small}">' + "<br>".join(escape(line) for line in brand.address) + "</p>"
    links = brand._links_for(tag)
    if links:
        footer += (
            f'<p style="{small}">'
            + " · ".join(
                f'<a href="{escape(item.url, quote=True)}" style="{link_style}">{escape(item.label)}</a>'
                for item in links
            )
            + "</p>"
        )
    table = 'role="presentation" cellpadding="0" cellspacing="0" border="0"'
    return (
        f'<!doctype html><html lang="{escape(tag, quote=True)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        f"<title>{escape(subject)}</title></head>"
        f'<body style="margin:0;padding:0;background:{_BRANDED_CANVAS}">'
        f'<table {table} width="100%" style="background:{_BRANDED_CANVAS}"><tr>'
        '<td align="center" style="padding:24px 12px">'
        f'<table {table} width="600" style="width:100%;max-width:600px;background:#ffffff;'
        f'border-top:4px solid {brand.colour}">'
        f'<tr><td style="padding:24px 32px 0">{head}</td></tr>'
        f'<tr><td style="padding:24px 32px 8px;font-family:{font};font-size:16px;line-height:1.5;'
        f'color:{_BRANDED_INK}"><p style="margin:0 0 16px">{escape(intro)}</p>'
        f'<p style="margin:0 0 24px">{escape(body)}</p>{button}</td></tr>'
        f'<tr><td style="padding:24px 32px">{footer}</td></tr>'
        "</table></td></tr></table></body></html>"
    )


def _layout(
    *,
    subject: str,
    lang: str,
    intro: str,
    body: str,
    action: tuple[str, str] | None,
    outro: str,
    unsubscribe: MailUnsubscribe | None = None,
    brand: MailBrand | None = None,
) -> tuple[str, str]:
    """``(html, text)``: the one layout every mail goes through, branded or plain."""
    tag = _lang_attribute(lang)
    chosen = brand if brand is not None else _brand
    document = _plain_document if chosen is None else partial(_branded_document, chosen)
    html = document(
        subject=subject, tag=tag, intro=intro, body=body, action=action, outro=outro, unsubscribe=unsubscribe
    )
    separator = _LINK_SEPARATORS.get(_language(tag).lower(), _LINK_SEPARATOR)
    text = f"{intro}\n\n{body}"
    if action is not None:
        cta, link = action
        text += f"\n\n{cta}{separator}{link}"
    text += f"\n\n{outro}"
    if unsubscribe is not None:
        text += f"\n\n{unsubscribe.label}{separator}{unsubscribe.page}"
    if chosen is not None:
        lines = [*chosen.address, *(f"{item.label}{separator}{item.url}" for item in chosen._links_for(tag))]
        if lines:
            text += "\n\n" + "\n".join(lines)
    return html, text


def render_message(
    *,
    subject: str,
    lang: str,
    intro: str,
    body: str,
    cta: str,
    link: str,
    outro: str,
    unsubscribe: MailUnsubscribe | None = None,
    brand: MailBrand | None = None,
) -> tuple[str, str]:
    """``(html, text)`` for a transactional mail: greeting, one paragraph, one link, footer
    (keksdose ``infrastructure/email.py:50``).

    The one place a mail's layout is decided; the callers own the words. ``html`` is a
    WHOLE document — ``<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
    <title>{subject}</title></head><body>…</body></html>`` — because a bare fragment is one
    more mark against a mail with a spam filter (Kurvenschmiede's Outlook finding).
    ``lang`` is the language the words are in (``de-CH``, ``en``; :func:`pick_entry`'s
    key), ``subject`` the mail's subject.

    **Escaped here**, not by each caller: ``intro`` is built from a name, and a name may
    hold markup; the subject may hold one too. The plain-text half is not markup and stays
    exactly as written.

    ``link`` must be ``http(s)``; it is server-built from the app's base URL and a token
    the server minted. Unlike keksdose it is escaped inside the ``href`` too: ``&amp;`` in
    an attribute IS ``&`` to every HTML parser, so a query string survives, and a link can
    no longer close the attribute.

    The plain text's link line is ``{cta}: {link}``, typeset for ``lang``: French takes a
    no-break space before the colon (``Choisir\u00a0: https://…``), Chinese the full-width
    colon with no space (``阅读新条款：https://…``, 0.23), every other language ``: ``.

    ``unsubscribe`` (a notification mail, :class:`MailUnsubscribe`) adds a last line after
    the footer, linking its ``page``: escaped and typeset like the action line —
    ``{label}: {page}`` in the text half.

    ``brand`` (0.39, :class:`MailBrand`) lays it out as the company's card; without it the
    brand :func:`use_mail_brand` set, and without that the plain layout. The text half then
    ends with the brand's address and links, typeset like the action line.
    """
    _check_link(link, "a mail link")
    return _layout(
        subject=subject,
        lang=lang,
        intro=intro,
        body=body,
        action=(cta, link),
        outro=outro,
        unsubscribe=unsubscribe,
        brand=brand,
    )


@dataclass(frozen=True, slots=True)
class MailMessage:
    """One mail, ready to send: ``html`` may be ``None`` for a plain-text mail (kastlan).

    ``headers`` are extra mail headers — a notification mail's
    :func:`list_unsubscribe_headers` — which :class:`ResendClient` sends as Resend's
    ``headers`` object and an SMTP transport sets on its message. A :class:`ValueError` for
    a name that is no header name, or a line break in a value.

    ``idempotency_key`` is the send's own ``Idempotency-Key`` — a request header to the
    provider, not a mail header — for a mail a job may send again (notifications §9.4,
    :meth:`~eifi1_server_kit.notifications.MailMarker.idempotency_key`)::

        key = marker.idempotency_key(today, app_base_url=settings.app_base_url)
        message = replace(message, idempotency_key=key)

    :class:`ResendClient` sends it on both tries; ``None`` (account mail) is a random key
    per send. :class:`ConsoleMailer` ignores it. A :class:`ValueError` unless it is 1–256
    characters of printable ASCII with no space: Resend refuses a longer one, and it is
    one header line.
    """

    subject: str
    text: str
    html: str | None = None
    headers: Mapping[str, str] | None = None
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        for name, value in (self.headers or {}).items():
            if not _HEADER_NAME.fullmatch(name) or any(char in value for char in "\r\n\x00"):
                raise ValueError(f"a mail header is a name and a one-line value: {name[:40]!r}")
        if self.idempotency_key is not None and not _IDEMPOTENCY_KEY.fullmatch(self.idempotency_key):
            raise ValueError(
                f"an idempotency key is 1–256 printable ASCII characters, no space: {self.idempotency_key[:60]!r}"
            )


@dataclass(frozen=True, slots=True)
class HtmlMailMessage(MailMessage):
    """A :class:`MailMessage` whose ``html`` is always there, as :func:`test_mail_message`
    returns it: an app whose own send takes ``html: str`` passes ``message.html`` as it is
    (keksdose N2, 0.16.0). Every :class:`MailMessage` rule holds; ``html`` is required."""

    html: str


@dataclass(frozen=True, slots=True)
class MailText:
    """One mail's words in one language (Kurvenschmiede ``MailText``).

    Keep a table per mail — ``{"de-CH": MailText(…), "en": MailText(…), …}`` — and render
    the recipient's row with :func:`render_mail`, which picks it and knows its language;
    or choose it with :func:`pick_entry` and call :meth:`render`. Any part may hold
    ``{placeholders}`` (``{name}``, ``{hours}``), filled by :meth:`render`.
    """

    subject: str
    intro: str
    body: str
    cta: str
    outro: str

    def render(
        self,
        *,
        link: str,
        lang: str,
        unsubscribe: MailUnsubscribe | None = None,
        brand: MailBrand | None = None,
        **values: object,
    ) -> MailMessage:
        """The mail with ``values`` filled in and the layout of :func:`render_message`;
        ``lang`` is the language this row is written in (its key in the table), so no
        template may use a ``{lang}`` or ``{unsubscribe}`` placeholder.

        ``str.format`` runs on the TEMPLATE only, so braces in a person's name are text,
        never a format field; the name is HTML-escaped by the layout. A literal brace in a
        template is doubled (``{{``).

        ``unsubscribe`` makes it a notification mail: the footer line, and
        :attr:`MailMessage.headers` from its ``one_click``. Its ``label`` is used as
        written, never formatted. ``brand`` as :func:`render_message` takes it.
        """
        subject, intro, body, cta, outro = (
            part.format_map(values) for part in (self.subject, self.intro, self.body, self.cta, self.outro)
        )
        html, text = render_message(
            subject=subject,
            lang=lang,
            intro=intro,
            body=body,
            cta=cta,
            link=link,
            outro=outro,
            unsubscribe=unsubscribe,
            brand=brand,
        )
        headers = unsubscribe.headers if unsubscribe is not None else None
        return MailMessage(subject=subject, text=text, html=html, headers=headers)


def render_mail(
    locale: str | None,
    texts: Mapping[str, MailText],
    *,
    link: str,
    fallback: Sequence[str] = FALLBACK_LOCALES,
    unsubscribe: MailUnsubscribe | None = None,
    brand: MailBrand | None = None,
    **values: object,
) -> MailMessage:
    """The recipient's mail from a table: :func:`pick_entry` for ``locale``, then
    :meth:`MailText.render` with the row's own language in ``<html lang>``::

        message = render_mail(user.locale, RESET_TEXTS, link=link, name=greeting, hours=1)

    A notification mail passes ``unsubscribe`` (:class:`MailUnsubscribe`, its label picked
    for the same ``locale``): the footer line and the ``List-Unsubscribe`` headers::

        message = render_mail(user.locale, SHARED_TEXTS, link=link, actor=name, unsubscribe=way_out)
        await mailer.send(user.email, message, kind="share_granted")
    """
    lang, text = pick_entry(locale, texts, fallback=fallback)
    return text.render(link=link, lang=lang, unsubscribe=unsubscribe, brand=brand, **values)


class AccountNoticeKind(enum.StrEnum):
    """The account mails that carry no one-time token, as the ``kind`` they are sent and
    logged under (KS S5): each TELLS an address something rather than asking it to prove
    anything, so :class:`~eifi1_server_kit.auth.OneTimeTokenKind` has no word for them.
    Not ``MailKind``, which is :mod:`~eifi1_server_kit.user_admin`'s word for the mail an
    admin sends again. None has a switch or an unsubscribe link: they are about the
    account itself.

    The user-admin contract requires the first two of every app with an email change and
    an account deletion; the third is Kurvenschmiede's, for its admin transfer of work
    (notifications §9.3); the fifth tells an account a passkey was added (keksdose); the
    sixth announces a change to the terms or the privacy policy (legal decision 10)::

        await mailer.send(user.email, message, kind=AccountNoticeKind.ACCOUNT_DELETION)
    """

    #: To the OLD address when an account asks for a new one (user-admin §6.2): told,
    #: never handed the link. keksdose (``email_change_service.py:176``), kastlan
    #: (``account_service.py:126``) and Kurvenschmiede already send it under this word.
    EMAIL_CHANGE_NOTICE = "email_change_notice"
    #: The answer to the account's own deletion request (user-admin §6.4) — when it will
    #: be deleted, and how to undo it. keksdose's word (``account_deletion_service.py:279``);
    #: kastlan sent ``deletion`` and Kurvenschmiede ``deletion_request``.
    ACCOUNT_DELETION = "account_deletion"
    #: To the former owner when an admin hands their work on to another account
    #: (notifications §9.3), only while that account is ACTIVE: no switch, no unsubscribe
    #: link. Kurvenschmiede's (``admin_service.transfer``); the words stay its own.
    WORK_TRANSFERRED_NOTICE = "work_transferred_notice"
    #: To an author of reports made public by the round-0.38 migration (feedback §9.12):
    #: which reports others now see, what they never see, and how to keep one private.
    #: Once per person, through the app's once-marker (``feedback_published:<user_id>``).
    #: About the person's own data, so no switch and no unsubscribe link (kk, KS).
    FEEDBACK_PUBLISHED = "feedback_published"
    #: To the account's address when a passkey is added (0.21; keksdose's audit AU-1,
    #: ``passkey_service._announce_added``): a way in that no session cut-off reaches and a
    #: new password does not lock out, so one added behind the owner's back must not go
    #: unnoticed. keksdose's word, in the style of ``email_change_notice``; the words stay
    #: the app's.
    PASSKEY_ADDED_NOTICE = "passkey_added_notice"
    #: To every active account when the terms or the privacy policy change (0.22; legal
    #: decision 10, keksdose's legal audit): the page, the day it takes effect, at least 30
    #: days ahead, and the way to object. The terms promise it, so no switch and no
    #: unsubscribe link. The words are the kit's (:mod:`eifi1_server_kit.legal`), as the
    #: legal pages' shared sections are ui-kit's.
    LEGAL_CHANGE = "legal_change"
    #: To an account whose two-factor sign-in an administrator switched off (0.32, Marcel
    #: 2026-11-14): a way in got weaker without the owner's hand, so the owner is told.
    TWO_FACTOR_RESET_NOTICE = "two_factor_reset_notice"


# --- the test mail (admin-harmonization §9.2, 0.15) --------------------------------------

#: The ``kind`` the admin's test mail is sent and logged under, and its metric label
#: (keksdose ``record_email``; kastlan's kinds at ``email.py:65``).
MAIL_TEST_KIND = "mail_test"

#: ``POST /admin/mail/test`` (kastlan: ``/platform/mail/test``): 3 per 10 minutes per
#: account, beside the app's other limiters (§9.2.1, §9.2.6).
MAIL_TEST_LIMIT = Budget(3, 600)


class MailTestResult(BaseModel):
    """The test route's answer, ``{sent, mail_backend}`` (§9.2.1). ``sent`` is the app's
    own ``send``'s bool; a console transport answers ``True`` although nothing left the
    server, so the page reads ``mail_backend`` first (§9.2.4). The provider's error stays in
    the server log (§9.2.7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sent: bool
    #: The app's transport as its admin page already reports it: ``console``, ``resend``,
    #: ``smtp``.
    mail_backend: str


@dataclass(frozen=True, slots=True)
class _TestMailText:
    subject: str
    intro: str
    body: str
    outro: str


#: The test mail's words (§9.2.3): the app, the transport and the time; never the
#: recipient. ``{app}``, ``{backend}`` and ``{time}`` are filled in.
_TEST_MAIL_TEXTS: Mapping[str, _TestMailText] = {
    "de-CH": _TestMailText(
        subject="Testmail von {app}",
        intro="Dies ist eine Testmail.",
        body="{app} hat sie am {time} über den Mailversand «{backend}» verschickt.",
        outro="Wenn sie bei Ihnen angekommen ist, funktioniert der Mailversand. Sie müssen nicht antworten.",
    ),
    "en": _TestMailText(
        subject="Test mail from {app}",
        intro="This is a test mail.",
        body="{app} sent it through the mail transport “{backend}” on {time}.",
        outro="If it reached you, the app's mail works. There is no need to reply.",
    ),
    "es": _TestMailText(
        subject="Correo de prueba de {app}",
        intro="Este es un correo de prueba.",
        body="{app} lo envió el {time} a través del transporte de correo «{backend}».",
        outro="Si le ha llegado, el envío de correo funciona. No hace falta responder.",
    ),
    "fr": _TestMailText(
        subject="E-mail de test de {app}",
        intro="Ceci est un e-mail de test.",
        body="{app} l’a envoyé le {time} par le transport d’e-mail «\u00a0{backend}\u00a0».",
        outro="S’il vous est parvenu, l’envoi d’e-mails fonctionne. Inutile d’y répondre.",
    ),
    "hu": _TestMailText(
        subject="Tesztlevél – {app}",
        intro="Ez egy tesztlevél.",
        body="A(z) {app} ekkor küldte el a(z) „{backend}” levélküldőn keresztül: {time}.",
        outro="Ha megérkezett Önhöz, a levélküldés működik. Nem kell válaszolnia.",
    ),
    "it": _TestMailText(
        subject="E-mail di prova da {app}",
        intro="Questa è un’e-mail di prova.",
        body="{app} l’ha inviata il {time} tramite il servizio di posta «{backend}».",
        outro="Se l’ha ricevuta, l’invio delle e-mail funziona. Non serve rispondere.",
    ),
    "zh": _TestMailText(
        subject="来自 {app} 的测试邮件",
        intro="这是一封测试邮件。",
        body="{app} 于 {time} 通过邮件通道“{backend}”发送了此邮件。",
        outro="如果您收到了这封邮件，说明邮件发送正常。无需回复。",
    ),
}


def test_mail_message(
    locale: str | None, *, app_name: str, backend: str, sent_at: datetime, brand: MailBrand | None = None
) -> HtmlMailMessage:
    """The admin's test mail (§9.2.3) in the admin's language, through :func:`pick_entry`'s
    fallback: subject "Test mail from {app}", a body naming the transport and the time
    (UTC, ``2026-10-19 14:05 UTC``). It names no recipient, so the route's log line and
    the mail never carry the address. No link: a whole escaped document as
    :func:`render_message` lays one out, the plain text beside it.

    The route awaits the app's own send and returns its bool — never an after-commit hook::

        message = test_mail_message(admin.locale, app_name="Kurvenschmiede", backend=backend, sent_at=now)
        sent = await mailer.send(admin.email, message, kind=MAIL_TEST_KIND)
        return MailTestResult(sent=sent, mail_backend=backend)

    ``sent_at`` must be aware; a naive one is a :class:`ValueError`. The answer is an
    :class:`HtmlMailMessage`: its ``html`` is a ``str``, never ``None``. It is laid out with
    the app's brand (:func:`use_mail_brand`, or ``brand``), so it shows what a real mail
    will look like.
    """
    if sent_at.tzinfo is None or sent_at.utcoffset() is None:
        raise ValueError("sent_at must carry a time zone")
    lang, row = pick_entry(locale, _TEST_MAIL_TEXTS)
    values = {"app": app_name, "backend": backend, "time": sent_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")}
    subject, intro, body, outro = (part.format_map(values) for part in (row.subject, row.intro, row.body, row.outro))
    html, text = _layout(subject=subject, lang=lang, intro=intro, body=body, action=None, outro=outro, brand=brand)
    return HtmlMailMessage(subject=subject, text=text, html=html)


# pytest collects a ``test_*`` function an app's test module imports; this one is not a test.
test_mail_message.__test__ = False  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]


class Mailer(Protocol):
    """What sends a mail: :class:`ResendClient`, :class:`ConsoleMailer`, or a test's fake."""

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        """Send one mail; whether it went out. Never raises.

        ``kind`` is what the mail is FOR — a small enum fit for a log line or a metric
        label, which the recipient's address never is: a
        :class:`~eifi1_server_kit.auth.OneTimeTokenKind` (``verification``,
        ``password_reset``, ``invitation``, ``email_change``), an
        :class:`AccountNoticeKind` (``email_change_notice``, ``account_deletion``,
        ``work_transferred_notice``), a
        :class:`~eifi1_server_kit.billing.BillingNoticeKind`, or — for a notification mail —
        its notification type's id (``share_granted``; notifications §3.6). An app whose own
        ``send`` takes a narrower kind widens it to its registry's ids.
        """
        ...


class ConsoleMailer:
    """The transport of an app without mail: log the mail instead of sending it.

    **By default only the kind is logged** (0.30, security): a deploy without a mail provider
    (Staunlabor's start) runs on it too, and there its log lines land in the hosted log for
    30 days — a reset or verification link there is a credential, the address the person's.
    The admin still gets an account mail's link once in the answer while mail goes to the
    console (``MailResult.link``, auth §12.5 item 11). **``show_content=True``** logs the
    recipient, the subject, the headers and the text, link included, as before 0.30: local
    development's, where a fresh checkout verifies an account by reading the backend log
    (keksdose's default) — pass it only there (``show_content=settings.database_is_local``).
    It logs at ``WARNING`` by default (0.31; ``INFO`` before): uvicorn's logging configuration
    leaves an app logger's ``INFO`` out, so the line was there and nobody saw it (Staunlabor,
    kastlan's choice all along). Pass ``level`` for another.
    """

    def __init__(
        self, *, level: int = logging.WARNING, log: logging.Logger = logger, show_content: bool = False
    ) -> None:
        self._level = level
        self._log = log
        self._show = show_content

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        if not self._show:
            self._log.log(self._level, "[email:console] %s (content not logged; show_content=True shows it)", kind)
        elif message.headers:
            headers = "".join(f"{name}: {value}\n" for name, value in message.headers.items())
            self._log.log(
                self._level,
                "[email:console] %s to=%s subject=%s\n%s\n%s",
                kind,
                to,
                message.subject,
                headers,
                message.text,
            )
        else:
            self._log.log(
                self._level, "[email:console] %s to=%s subject=%s\n%s", kind, to, message.subject, message.text
            )
        return True


def _require_httpx() -> None:
    try:
        import httpx  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "ResendClient needs httpx: install the kit with its mail extra, eifi1-server-kit[mail]."
        ) from exc


def support_address(from_address: str, *, local: str = SUPPORT_LOCAL_PART) -> str:
    """``support@<the sender's domain>``: the default of each app's ``*_EMAIL_REPLY_TO``
    setting. ``"Kurvenschmiede <noreply@kurvenschmiede.app>"`` →
    ``"support@kurvenschmiede.app"``. Cloudflare Email Routing forwards ``support@`` on all
    three apps' domains (2026-10-07); the mails come from ``noreply@``, which nobody
    reads."""
    address = from_address.strip()
    if address.endswith(">") and "<" in address:
        address = address[address.rindex("<") + 1 : -1]
    _, at, domain = address.rpartition("@")
    domain = domain.strip().lower()
    if not at or "." not in domain or any(char.isspace() for char in domain):
        raise ValueError(f"no domain in the sender address {from_address!r}")
    return f"{local}@{domain}"


class ResendClient:
    """One POST to Resend's HTTP API per mail (keksdose, Kurvenschmiede ``send_email``).

    ``api_key`` and ``from_address`` are injected — the app's settings, never read here;
    ``from_address`` must be on a domain verified with Resend. ``reply_to`` is where a
    reply goes — the app's ``*_EMAIL_REPLY_TO`` setting, by default
    ``support_address(from_address)``; ``None`` or empty sends none. ``client`` is an
    ``httpx.AsyncClient`` the app owns and closes (tests pass one with a
    ``MockTransport``); without it each send opens and closes its own.

    **At most one retry**, and only where a second attempt can help: a transport error (no
    connection, a timeout) or an answer of ``429`` / ``5xx``. A ``4xx`` — a bad key, an
    unverified sender — fails at once. Both attempts carry the same ``Idempotency-Key``, so
    a first attempt that did reach Resend before the timeout is not sent twice: the
    message's :attr:`~MailMessage.idempotency_key` where it has one (a job's notification
    mail, notifications §9.4), else a random ``{kind}-{uuid}``. No queue, no delivery
    tracking: a handful of mails, each awaited by somebody at the app.

    **Resend's idempotency** (its docs, 2026-10-14): a key is kept 24 hours; the same key
    with the same body answers the first request's answer, and nothing is sent again; a
    ``409`` is the same key while its first request is still in progress
    (``concurrent_idempotent_requests``) or with another body
    (``invalid_idempotent_request``). A ``409`` is "not sent" here and not retried: the
    request that holds the key has the mail, and a job's next run tries again under the
    next day's key.

    **The log lines name the ``kind``, the status and Resend's error ``name``, never the
    recipient** (0.21, kastlan ``infrastructure/email.py:100-138``): never Resend's body,
    whose ``message`` can name the address it refused (``Invalid `to` field…``), and a log
    is kept for 30 days. A ``name`` that is not a plain identifier (``validation_error``) is
    left out too. The kastlan reuse audit (proposal 12) found 0.20's ``response.text[:500]``.
    """

    def __init__(
        self,
        *,
        api_key: str,
        from_address: str,
        timeout: float = TIMEOUT_SECONDS,
        retry_delay: float = 0.5,
        endpoint: str = RESEND_ENDPOINT,
        client: httpx.AsyncClient | None = None,
        reply_to: str | None = None,
    ) -> None:
        _require_httpx()
        if not api_key:
            raise ValueError("ResendClient needs an API key")
        if not from_address:
            raise ValueError("ResendClient needs a from address")
        self._api_key = api_key
        self._from = from_address
        self._timeout = timeout
        self._retry_delay = retry_delay
        self._endpoint = endpoint
        self._client = client
        self._reply_to = (reply_to or "").strip() or None

    def _payload(self, to: str, message: MailMessage) -> dict[str, object]:
        payload: dict[str, object] = {
            "from": self._from,
            "to": [to],
            "subject": message.subject,
            "text": message.text,
        }
        if message.html is not None:
            payload["html"] = message.html
        if self._reply_to is not None:
            payload["reply_to"] = [self._reply_to]
        if message.headers:
            # Resend's own field for mail headers, beside the request's HTTP headers.
            payload["headers"] = dict(message.headers)
        return payload

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        """Send ``message`` to ``to``; whether Resend accepted it. Never raises."""
        key = message.idempotency_key if message.idempotency_key is not None else f"{kind}-{uuid.uuid4()}"
        headers = {"Authorization": f"Bearer {self._api_key}", "Idempotency-Key": key}
        payload = self._payload(to, message)
        sent = await self._attempt(headers, payload, kind=kind, attempt=1)
        if sent is None:
            await asyncio.sleep(self._retry_delay)
            sent = await self._attempt(headers, payload, kind=kind, attempt=2)
        return sent is True

    async def _attempt(
        self, headers: dict[str, str], payload: dict[str, object], *, kind: str, attempt: int
    ) -> bool | None:
        """One POST: ``True`` sent, ``False`` refused for good, ``None`` worth one more try."""
        import httpx

        try:
            if self._client is not None:
                response = await self._client.post(self._endpoint, headers=headers, json=payload, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(self._endpoint, headers=headers, json=payload)
        except httpx.TransportError as exc:
            logger.warning("Could not reach Resend for the %s mail (attempt %d): %r", kind, attempt, exc)
            return None
        except httpx.HTTPError:
            logger.exception("The Resend call for the %s mail failed", kind)
            return False
        if response.status_code < 400:
            return True
        # The status and Resend's error name only: its message can name the recipient.
        logger.error(
            "Resend refused the %s mail (attempt %d): %s %s",
            kind,
            attempt,
            response.status_code,
            _resend_error_name(response),
        )
        return None if response.status_code == 429 or response.status_code >= 500 else False


def _resend_error_name(response: httpx.Response) -> str:
    """Resend's error ``name`` (``validation_error``, ``rate_limit_exceeded``), never its
    ``message`` (kastlan ``_resend_error_name``); ``""`` when the body has none, or one that
    is not a plain identifier — whatever else it holds stays out of the log."""
    try:
        body = response.json()
    except ValueError:
        return ""
    name = body.get("name") if isinstance(body, dict) else None
    return name if isinstance(name, str) and _ERROR_NAME.fullmatch(name) else ""


# --- the transport from the app's settings (0.34) -----------------------------------------

#: The transports a setting can name: ``resend`` sends, ``console`` logs.
MailBackend = Literal["console", "resend"]
#: What :attr:`SettingsMailer.backend_name` says for the console where ``refuse_console`` is
#: set (keksdose's ``reported_backend``, audit 2026-11-22 AC-1): not ``"console"``, so the
#: account layer hands no minted link back (``AuthDeps.mail_backend``), and not ``"resend"``,
#: which would be a lie.
CONSOLE_REFUSED: Final = "console_refused"


class MailSettings(BaseModel):
    """The mail settings, for the app's settings to INHERIT, so each reads its own variables
    (``KURVENSCHMIEDE_EMAIL_BACKEND``, ``KEKSDOSE_RESEND_API_KEY``) — the four names
    keksdose, Kurvenschmiede and kastlan each declared::

        class Settings(BaseSettings, MailSettings, JobsSettings):
            model_config = SettingsConfigDict(env_prefix="KURVENSCHMIEDE_")
            email_from: str = "Kurvenschmiede <noreply@kurvenschmiede.app>"

    An app with other names (Staunlabor's ``mail_backend``, ``mail_from``,
    ``contact_email``) hands :class:`SettingsMailer` a function building one from them.
    """

    model_config = ConfigDict(from_attributes=True)

    #: ``resend`` posts each mail to Resend; anything else is ``console``
    #: (:func:`mail_backend`), so a typo cannot mint a third transport that sends nothing.
    email_backend: str = "console"
    #: Resend's API key, a secret: read only by the ``resend`` transport, which fails every
    #: mail (logged by its kind) while it is unset or blank.
    resend_api_key: SecretStr | None = None
    #: The sender, on a domain verified with Resend: ``"Kurvenschmiede <noreply@…>"``.
    email_from: str = ""
    #: Where a reply goes; blank is ``support@`` on the sender's domain (:func:`support_address`).
    email_reply_to: str = ""


class MailConfig(Protocol):
    """What :class:`SettingsMailer` reads: :class:`MailSettings`, or an app's own settings with
    the same four names (a plain ``str`` key too)."""

    @property
    def email_backend(self) -> str: ...

    @property
    def resend_api_key(self) -> SecretStr | str | None: ...

    @property
    def email_from(self) -> str: ...

    @property
    def email_reply_to(self) -> str: ...


def mail_backend(name: str | None) -> MailBackend:
    """``"resend"`` only when Resend is named (any case, any blanks around it); ``"console"``
    for everything else — the one place a setting becomes a transport, so the admin's page
    never reports a third value (Kurvenschmiede's and keksdose's ``active_backend``)."""
    return "resend" if (name or "").strip().lower() == "resend" else "console"


def reply_to_address(settings: MailConfig) -> str | None:
    """Where a reply goes: ``email_reply_to``, else ``support@`` on ``email_from``'s domain
    (:func:`support_address`), else ``None`` — a sender with no domain sends no
    ``Reply-To`` rather than failing the mail (Kurvenschmiede's ``reply_to``, kastlan's
    ``reply_address``)."""
    if chosen := settings.email_reply_to.strip():
        return chosen
    try:
        return support_address(settings.email_from)
    except ValueError:
        return None


def _secret(value: SecretStr | str | None) -> str:
    text = value.get_secret_value() if isinstance(value, SecretStr) else value
    return (text or "").strip()


class UnsentMailer:
    """A transport that sends nothing and says why, once per mail, by its kind — never by the
    address, which is somebody's who asked for a link (Kurvenschmiede's ``_Unconfigured``,
    keksdose's ``no_api_key`` and ``console_in_prod``). Every ``send`` answers ``False``, so a
    caller that retries (a notice's outbox, the legal-change run) sends it once the settings
    are right."""

    def __init__(self, reason: str, *, log: logging.Logger = logger) -> None:
        self.reason = reason
        self._log = log

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        self._log.error("%s; the %s mail was not sent", self.reason, kind)
        return False


class SettingsMailer:
    """The app's one :class:`Mailer`, chosen by its :class:`MailSettings` (0.34)::

        mailer = SettingsMailer(get_settings, show_content=settings.is_development)
        deps = AuthDeps(..., mailer=mailer, mail_backend=mailer.backend_name)

    ``settings`` is the settings, or a function answering them (``get_settings``), read at
    every send — so a test that changes the backend is heard — and the transport is built
    once per configuration, not once per mail:

    * ``resend`` — :class:`ResendClient` with ``email_from`` and :func:`reply_to_address`
      (``client`` is handed on: a test's ``MockTransport``). No key or no sender: an
      :class:`UnsentMailer` — every mail fails with one ERROR line naming its kind;
    * anything else — :class:`ConsoleMailer` on ``log``, which logs only the kind unless
      ``show_content`` (a laptop's: the link is what a developer reads). With
      ``refuse_console`` (keksdose's production, where a console left on is a forgotten
      setting, not a choice) an :class:`UnsentMailer` instead, and :attr:`backend_name` says
      :data:`CONSOLE_REFUSED`.

    **A demo address is skipped and answered as sent** (landing-demo §6.4, Kurvenschmiede's
    ``send``): ``demo+…@demo.<domain>`` reaches nobody, and a reset asked for one answers as
    every other does. ``demo_domain`` narrows it to the app's own; ``skip_demo=False`` turns
    it off. Never raises, as every transport.
    """

    def __init__(
        self,
        settings: MailConfig | Callable[[], MailConfig],
        *,
        show_content: bool = False,
        refuse_console: bool = False,
        skip_demo: bool = True,
        demo_domain: str | None = None,
        log: logging.Logger = logger,
        console_level: int = logging.WARNING,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._show = show_content
        self._refuse_console = refuse_console
        self._skip_demo = skip_demo
        self._demo_domain = demo_domain
        self._log = log
        self._level = console_level
        self._client = client
        self._built: tuple[tuple[str, str, str, str | None], Mailer] | None = None

    def _current(self) -> MailConfig:
        settings = self._settings
        return settings() if callable(settings) else settings  # ty: ignore[invalid-explicit-return] — no MailConfig is callable

    @property
    def backend(self) -> MailBackend:
        """The transport the settings name now: ``"resend"`` or ``"console"``."""
        return mail_backend(self._current().email_backend)

    @property
    def backend_name(self) -> str:
        """The transport as the account layer and the admin's page report it
        (``AuthDeps.mail_backend``): :attr:`backend`, or :data:`CONSOLE_REFUSED` for a console
        the mailer refuses — so no minted link is handed back where nothing is sent."""
        backend = self.backend
        return CONSOLE_REFUSED if backend == "console" and self._refuse_console else backend

    @property
    def reply_to(self) -> str | None:
        """:func:`reply_to_address` of the settings now."""
        return reply_to_address(self._current())

    def transport(self) -> Mailer:
        """The transport for the settings now, built once per configuration."""
        settings = self._current()
        backend = mail_backend(settings.email_backend)
        key = (backend, _secret(settings.resend_api_key), settings.email_from.strip(), reply_to_address(settings))
        if self._built is not None and self._built[0] == key:
            return self._built[1]
        made = self._build(*key)
        self._built = (key, made)
        return made

    def _build(self, backend: str, api_key: str, sender: str, reply_to: str | None) -> Mailer:
        if backend == "resend":
            if not api_key:
                return UnsentMailer("email_backend is resend but resend_api_key is empty", log=self._log)
            if not sender:
                return UnsentMailer("email_backend is resend but email_from is empty", log=self._log)
            return ResendClient(api_key=api_key, from_address=sender, reply_to=reply_to, client=self._client)
        if self._refuse_console:
            return UnsentMailer("email_backend is console where mail must be sent (set it to resend)", log=self._log)
        return ConsoleMailer(level=self._level, log=self._log, show_content=self._show)

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        """Send one mail through the transport the settings name; whether it went. Never raises."""
        if self._skip_demo and _is_demo_address(to, self._demo_domain):
            return True
        return await self.transport().send(to, message, kind=kind)


def _is_demo_address(email: str, domain: str | None) -> bool:
    # ``demo`` imports this module's neighbours (``auth``); imported here, so ``mail`` stays a leaf.
    from eifi1_server_kit.demo import is_demo_address

    return is_demo_address(email, domain)
