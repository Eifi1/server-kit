"""A small help corpus in two languages, shaped as keksdose's and kastlan's generated ones."""

from __future__ import annotations

from typing import Any

from eifi1_server_kit.assistant import HelpCorpus, SearchTuning


def _topic(
    topic_id: str,
    kind: str,
    route: str,
    title: tuple[str, str],
    body: tuple[str, str],
    keywords: tuple[list[str], list[str]] = ([], []),
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": topic_id,
        "kind": kind,
        "route": route,
        "title": {"en": title[0], "de-CH": title[1]},
        "keywords": {"en": keywords[0], "de-CH": keywords[1]},
        "body": {"en": body[0], "de-CH": body[1]},
        **extra,
    }


TOPICS: list[dict[str, Any]] = [
    _topic(
        "page.budget",
        "page",
        "/budget",
        ("Budget", "Budget"),
        (
            "Ready to Assign is the money you have not given a job yet. Assign your money to a category "
            "until Ready to Assign is zero. Your budget shows each category with its money for the month.",
            "Zuzuweisen ist das Geld, dem Sie noch keine Aufgabe gegeben haben.",
        ),
        (["plan", "envelopes"], ["Plan"]),
        tour_id=None,
    ),
    _topic(
        "report.spending",
        "report",
        "/reports/spending",
        ("Spending", "Ausgaben"),
        ("What you spent per category over your chosen period.", "Was Sie pro Kategorie ausgegeben haben."),
    ),
    _topic(
        "setting.twofactor",
        "setting",
        "/settings/security",
        ("Two-factor authentication", "Zwei-Faktor-Authentisierung"),
        (
            "Turn on 2FA to protect your account with a code from an authenticator app.",
            "Schalten Sie 2FA ein, um Ihr Konto mit einem Code zu schützen.",
        ),
        (["2fa", "totp", "security"], ["2fa", "Sicherheit"]),
        anchor="settings-security-card",
    ),
    _topic(
        "setting.theme",
        "setting",
        "/settings/appearance",
        ("Theme", "Design"),
        ("Choose a light, dark or system appearance for your screen.", "Wählen Sie ein helles oder dunkles Design."),
        (["dark mode", "light"], ["dunkel", "hell"]),
        anchor="settings-appearance-card",
    ),
    _topic(
        "tour.budget",
        "tour",
        "/budget",
        ("Budget tour", "Budget-Tour"),
        (
            "Learn how to assign money step by step. Ready to Assign shows what is left. "
            "Then move money between categories.",
            "Lernen Sie, Geld zuzuweisen.",
        ),
        tour_id="budget",
    ),
    _topic(
        "page.admin",
        "page",
        "/admin",
        ("Administration", "Verwaltung"),
        ("Manage the users and their invitations.", "Verwalten Sie die Benutzer."),
        roles=["admin"],
    ),
    _topic(
        "page.accounts",
        "page",
        "/accounts",
        ("Accounts", "Konten"),
        ("Your accounts and their balances, your money in one place.", "Ihre Konten und ihre Salden."),
    ),
    _topic(
        "page.invoices",
        "page",
        "/invoices",
        ("Invoices", "Belege"),
        ("Scan receipts and check what they bought.", "Scannen Sie Quittungen."),
        (["receipts", "qr"], ["Quittungen", "QR"]),
    ),
]

DOCUMENT: dict[str, Any] = {"version": 1, "locales": ["en", "de-CH"], "topics": TOPICS}

#: kastlan's tuning of the search.
KASTLAN_TUNING = SearchTuning(
    short_tokens=frozenset({"qr"}), kind_weights={"tour": 0.75}, infix_min=5, drop_common_tokens=True
)


def corpus(**options: Any) -> HelpCorpus:
    return HelpCorpus(DOCUMENT, **options)
