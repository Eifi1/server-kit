"""The legal change's layer 2 on fakes: a recording mailer, a record of changes, the app's day."""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from datetime import date

from eifi1_server_kit.legal import LegalChange, LegalChangeRecipient
from eifi1_server_kit.legal.service import LegalChanges
from eifi1_server_kit.legal.testing import InMemoryLegalChangeMails
from eifi1_server_kit.mail import MailMessage

TODAY = date(2026, 12, 1)
#: Open today, the terms, and the privacy policy the same day: the terms list first.
TERMS = LegalChange("terms", announced=date(2026, 11, 25), effective=date(2027, 1, 5))
PRIVACY = LegalChange("privacy", announced=date(2026, 12, 1), effective=date(2027, 1, 5), href="/privacy?v=2")
#: Announced later: not yet.
LATER = LegalChange("terms", announced=date(2026, 12, 10), effective=date(2027, 1, 20))
#: Its mail was due by 2026-11-20: too late, but not in effect yet.
LATE = LegalChange("privacy", announced=date(2026, 10, 1), effective=date(2026, 12, 20))
#: In effect a month ago: past.
PAST = LegalChange("terms", announced=date(2026, 9, 1), effective=date(2026, 11, 1))
RECORD = (PAST, LATE, LATER, PRIVACY, TERMS)


class Mailer:
    """Takes every mail but those to ``refuse``; waits on ``gate`` when one is set."""

    def __init__(self, refuse: Collection[str] = ()) -> None:
        self.refuse = set(refuse)
        self.sent: list[tuple[str, str, str | None]] = []
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def send(self, to: str, message: MailMessage, *, kind: str = "other") -> bool:
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if to in self.refuse:
            return False
        self.sent.append((to, kind, message.idempotency_key))
        return True


def people(*ids: int) -> list[LegalChangeRecipient[int]]:
    return [LegalChangeRecipient(user_id, f"person{user_id}@example.org", "en") for user_id in ids]


async def no_sleep(_seconds: float) -> None:
    return None


def legal_for(mailer: Mailer, *, record: tuple[LegalChange, ...] = RECORD, **options: object) -> LegalChanges:
    values: dict[str, object] = {
        "mailer": mailer,
        "app_name": "Kurvenschmiede",
        "app_base_url": "https://kurvenschmiede.app",
        "today": lambda: TODAY,
        "pause": 0.0,
        "sleep": no_sleep,
    }
    values.update(options)
    return LegalChanges(record, **values)  # type: ignore[arg-type]


def store_of(*ids: int, rows: Collection[tuple[str, int]] = ()) -> InMemoryLegalChangeMails:
    return InMemoryLegalChangeMails(people(*ids), rows=rows)
