"""A company's mail (0.39): :class:`MailBrand`, :func:`use_mail_brand` and the branded card."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from html import escape

import pytest

from eifi1_server_kit.mail import (
    MailBrand,
    MailLink,
    MailLogo,
    MailText,
    MailUnsubscribe,
    mail_brand,
    render_mail,
    render_message,
    test_mail_message,
    use_mail_brand,
)

LINK = "https://app.example/reset-password?token=abc&lang=en"
LOGO = MailLogo(url="https://app.example/mail/logo@2x.png", width=160, height=40)
LINKS = {
    "de-CH": (
        MailLink("Impressum", "https://app.example/impressum"),
        MailLink("Datenschutz", "https://app.example/privacy"),
    ),
    "en": (MailLink("Imprint", "https://app.example/impressum"), MailLink("Privacy", "https://app.example/privacy")),
}
BRAND = MailBrand(
    name="Acme <Werke>",
    colour="#0B5CAD",
    logo=LOGO,
    font="'Frutiger', Arial, sans-serif",
    button_radius=0,
    address=("Acme Werke AG", "Musterstrasse 1 & 3, 9000 St. Gallen"),
    links=LINKS,
)
TEXTS = {
    "de-CH": MailText(subject="Passwort", intro="Hallo {name}", body="Ihr Link.", cta="Zurücksetzen", outro="Gruss"),
    "en": MailText(subject="Password", intro="Hi {name}", body="Your link.", cta="Reset", outro="Cheers"),
}


@pytest.fixture(autouse=True)
def no_brand_after() -> Iterator[None]:
    yield
    use_mail_brand(None)


def _render(**kwargs: object) -> tuple[str, str]:
    parts: dict[str, object] = {
        "subject": "Reset",
        "lang": "de-CH",
        "intro": "Hallo <Ann>",
        "body": "Ihr Link.",
        "cta": "Zurücksetzen",
        "link": LINK,
        "outro": "Gruss",
    }
    parts.update(kwargs)
    return render_message(**parts)  # type: ignore[arg-type]


def test_a_branded_mail_is_the_companys_card() -> None:
    html, text = _render(brand=BRAND)
    assert html.startswith('<!doctype html><html lang="de-CH"><head><meta charset="utf-8">')
    assert '<meta name="color-scheme" content="light">' in html
    assert "<title>Reset</title>" in html
    # The rule along the top and the button carry the brand's colour, lower-cased.
    assert "border-top:4px solid #0b5cad" in html
    assert '<td style="background:#0b5cad;border-radius:0px">' in html
    assert 'color:#ffffff;text-decoration:none;border-radius:0px">Zurücksetzen</a>' in html
    # The logo, its size and its alt text, escaped.
    assert '<img src="https://app.example/mail/logo@2x.png" width="160" height="40" alt="Acme &lt;Werke&gt;"' in html
    # The font stack, its quotes as an attribute holds them.
    assert "font-family:&#x27;Frutiger&#x27;, Arial, sans-serif" in html
    # The link is escaped as an attribute: a query string survives.
    assert 'href="https://app.example/reset-password?token=abc&amp;lang=en"' in html
    # The greeting is escaped, the footer holds the address and the row's links.
    assert "Hallo &lt;Ann&gt;" in html
    assert "Acme Werke AG<br>Musterstrasse 1 &amp; 3, 9000 St. Gallen" in html
    assert '<a href="https://app.example/impressum" style="color:#64748b">Impressum</a> · ' in html
    assert html.endswith("</td></tr></table></td></tr></table></body></html>")
    assert text == (
        "Hallo <Ann>\n\nIhr Link.\n\nZurücksetzen: " + LINK + "\n\nGruss\n\n"
        "Acme Werke AG\nMusterstrasse 1 & 3, 9000 St. Gallen\n"
        "Impressum: https://app.example/impressum\nDatenschutz: https://app.example/privacy"
    )


def test_without_a_logo_the_name_heads_the_card() -> None:
    html, _ = _render(brand=MailBrand(name="Acme & Co", colour="#0b5cad"))
    assert '<span style="font-family:Arial, Helvetica, sans-serif;font-size:20px;font-weight:700;' in html
    assert ">Acme &amp; Co</span>" in html
    assert "<img" not in html


def test_the_links_follow_the_mails_language_and_its_fallback() -> None:
    _, english = _render(brand=BRAND, lang="en")
    assert english.endswith("Imprint: https://app.example/impressum\nPrivacy: https://app.example/privacy")
    # French has no row: the fallback reads German, typeset with the French colon.
    html, french = _render(brand=BRAND, lang="fr")
    assert ">Impressum</a>" in html
    assert french.endswith("Datenschutz : https://app.example/privacy")


def test_the_unsubscribe_line_stays_in_the_footer() -> None:
    way_out = MailUnsubscribe(label="Stop <these>", page="https://app.example/unsubscribe?token=t&x=1", one_click=None)
    html, text = _render(brand=BRAND, unsubscribe=way_out)
    line = '<a href="https://app.example/unsubscribe?token=t&amp;x=1" style="color:#64748b">Stop &lt;these&gt;</a>'
    assert html.index("Gruss</p>") < html.index(line) < html.index("Acme Werke AG")
    assert "\n\nStop <these>: https://app.example/unsubscribe?token=t&x=1\n\nAcme Werke AG\n" in text


def test_use_mail_brand_reaches_every_mail_until_it_is_taken_back() -> None:
    plain, _ = _render()
    assert mail_brand() is None
    use_mail_brand(BRAND)
    assert mail_brand() is BRAND
    branded, _ = _render()
    assert "border-top:4px solid #0b5cad" in branded
    message = render_mail("en", TEXTS, link=LINK, name="Ann")
    assert message.html is not None and ">Reset</a>" in message.html and "Privacy" in message.html
    test_mail = test_mail_message("en", app_name="Acme", backend="resend", sent_at=datetime(2026, 12, 11, tzinfo=UTC))
    assert "border-top:4px solid #0b5cad" in test_mail.html
    assert test_mail.text.endswith("Privacy: https://app.example/privacy")
    # A brand on the call wins over the one set.
    other = MailBrand(name="Other", colour="#7a1f1f")
    assert "border-top:4px solid #7a1f1f" in _render(brand=other)[0]
    use_mail_brand(None)
    assert _render()[0] == plain


def test_the_plain_layout_is_unchanged_without_a_brand() -> None:
    """Every app that sets no brand sends the mail it sent in 0.38, to the byte."""
    html, text = _render()
    assert html == (
        '<!doctype html><html lang="de-CH"><head><meta charset="utf-8"><title>Reset</title></head>'
        "<body><p>Hallo &lt;Ann&gt;</p><p>Ihr Link.</p>"
        '<p><a href="https://app.example/reset-password?token=abc&amp;lang=en">Zurücksetzen</a></p>'
        '<p style="color:#64748b;font-size:12px">Gruss</p></body></html>'
    )
    assert text == f"Hallo <Ann>\n\nIhr Link.\n\nZurücksetzen: {LINK}\n\nGruss"
    message = test_mail_message("en", app_name="A", backend="console", sent_at=datetime(2026, 12, 11, tzinfo=UTC))
    outro = escape(message.text.split("\n\n")[2])
    assert message.html.endswith(f'<p style="color:#64748b;font-size:12px">{outro}</p></body></html>')


def test_a_label_that_does_not_read_on_the_brand_colour_is_refused() -> None:
    with pytest.raises(
        ValueError, match=r"#ffffff\) on the brand's colour \(#f5f5f5\) is 1\.\d\d:1; a label needs 4\.5:1"
    ):
        MailBrand(name="Acme", colour="#f5f5f5")
    # A light brand colour with a dark label is fine.
    assert MailBrand(name="Acme", colour="#ffd200", on_colour="#1a1a1a").on_colour == "#1a1a1a"


@pytest.mark.parametrize("colour", ["#0b5cad80", "0b5cad", "#0b5", "blue", "#0b5cad;x:y"])
def test_a_colour_is_hex(colour: str) -> None:
    with pytest.raises(ValueError, match="#rrggbb"):
        MailBrand(name="Acme", colour=colour)


@pytest.mark.parametrize("font", ["Arial; background:url(x)", 'Arial"><script>', "Arial}", ""])
def test_a_font_is_a_stack_of_names(font: str) -> None:
    with pytest.raises(ValueError, match="font stack"):
        MailBrand(name="Acme", colour="#0b5cad", font=font)


def test_the_rest_is_checked_when_the_brand_is_made() -> None:
    with pytest.raises(ValueError, match="has a name"):
        MailBrand(name=" ", colour="#0b5cad")
    with pytest.raises(ValueError, match="0 to 24"):
        MailBrand(name="Acme", colour="#0b5cad", button_radius=30)
    with pytest.raises(KeyError):
        MailBrand(name="Acme", colour="#0b5cad", links={"fr": (MailLink("Mentions", "https://a.example/m"),)})
    with pytest.raises(ValueError, match="http"):
        MailLink("Imprint", "javascript:alert(1)")


@pytest.mark.parametrize(
    ("url", "width", "height", "match"),
    [
        ("http://app.example/logo.png", 160, 40, "https://"),
        ("https://app.example/my logo.png", 160, 40, "https://"),
        ("https://app.example/logo.png", 0, 40, "wide"),
        ("https://app.example/logo.png", 600, 40, "wide"),
        ("https://app.example/logo.png", 160, 0, "high"),
    ],
)
def test_a_logo_is_https_and_sized(url: str, width: int, height: int, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        MailLogo(url=url, width=width, height=height)


def test_the_brand_is_frozen_with_its_rows_as_tuples() -> None:
    brand = MailBrand(
        name="Acme", colour="#0b5cad", address=["A", "B"], links={"en": [MailLink("I", "https://a.example")]}
    )
    assert brand.address == ("A", "B")
    assert brand.links == {"en": (MailLink("I", "https://a.example"),)}
