"""The legal change's layer 2: the record of who was mailed, the admin's send, the daily send (0.34).

Round B of the kit inventory. keksdose (``domain/services/legal_change_service.py``, the admin's
``GET /admin/legal-changes`` and ``POST /admin/legal-changes/send``), Kurvenschmiede
(``domain/services/legal_change_service.py``, ``POST /ops/legal-changes``) and kastlan
(``domain/services/legal_changes.py``, its ``legal-change-mails`` job) each wrote the same
``legal_change_mails`` table, the same recipients and the same record around
:func:`~eifi1_server_kit.legal.send_legal_change_mails`. No FastAPI, no SQLAlchemy:

* :class:`LegalChangeMailStore` — the port: the accounts the notice is owed to, the ids already
  mailed for a change, the record of one more (written AND committed before the next mail goes,
  the send's own rule), and how far a change has come. ``eifi1_server_kit.legal.sql`` has the
  table and the store; ``eifi1_server_kit.legal.testing`` the fake and the contract suite.
* :class:`LegalChanges` — the app's record of changes with its mailer, built once::

      LEGAL = LegalChanges(lambda: LEGAL_CHANGES, mailer=mailer, app_name="Kurvenschmiede",
                           app_base_url=lambda: get_settings().app_base_url, today=zurich_today)

  :meth:`~LegalChanges.announcements` is ``GET /legal/changes``; :meth:`~LegalChanges.standing`
  the admin's list (keksdose's card); :meth:`~LegalChanges.send` one batch of one change (the
  admin's button, called again until it is complete); :meth:`~LegalChanges.send_due` every
  change whose mail is due today, one batch each (the daily job: Kurvenschmiede's route,
  kastlan's job).
"""

from __future__ import annotations

import asyncio
import enum
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import date
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from eifi1_server_kit.legal import (
    LEGAL_CHANGE_BATCH,
    LEGAL_CHANGE_PAUSE,
    LegalChange,
    LegalChangeAnnouncement,
    LegalChangePage,
    LegalChangeRecipient,
    LegalChangeRun,
    current_announcements,
    send_legal_change_mails,
)
from eifi1_server_kit.mail import Mailer

__all__ = [
    "LEGAL_CHANGE_KEY_WIDTH",
    "LegalChangeError",
    "LegalChangeErrorCode",
    "LegalChangeMailStore",
    "LegalChangeProgress",
    "LegalChangeSendResult",
    "LegalChangeStanding",
    "LegalChanges",
    "SendState",
    "StopReason",
    "send_state",
]

#: A change's key's stored width, ``<page>:<effective>``: ``privacy:2026-12-15`` is 18 characters;
#: room (Kurvenschmiede's and kastlan's ``VARCHAR(40)``).
LEGAL_CHANGE_KEY_WIDTH = 40
#: Where a change's mail stands on a day: ``open`` from its announced day through ``mail_by``,
#: ``not_yet`` before, ``too_late`` after (fewer than 30 days' notice are left: the change needs
#: a later effective day). keksdose's ``SendState``.
SendState = Literal["open", "not_yet", "too_late"]
#: Why a batch ended: ``done`` — every account mailed; ``partial`` — the list's end with a
#: failure in it (sending again tries exactly those); ``batch`` — the batch's mails were sent,
#: call again; ``failures`` — failures in a row stopped it (calling again at once would fail
#: the same way). keksdose's answer.
StopReason = Literal["done", "partial", "batch", "failures"]


class LegalChangeErrorCode(enum.StrEnum):
    """The ``code`` of a refusal of the admin's send."""

    #: No change in the record has that key (→ 404).
    LEGAL_CHANGE_UNKNOWN = "legal_change_unknown"
    #: A batch of the same change is running in this process (→ 409): a second one beside it
    #: would read the same "not yet mailed" list.
    LEGAL_CHANGE_SENDING = "legal_change_sending"


_STATUS = {LegalChangeErrorCode.LEGAL_CHANGE_UNKNOWN: 404, LegalChangeErrorCode.LEGAL_CHANGE_SENDING: 409}
_DETAIL = {
    LegalChangeErrorCode.LEGAL_CHANGE_UNKNOWN: "No change to the terms or the privacy policy is recorded under this key",
    LegalChangeErrorCode.LEGAL_CHANGE_SENDING: "This change's mail is already being sent",
}


class LegalChangeError(ValueError):
    """The admin's send refused, ``{"detail", "code"}`` at its status through
    :func:`~eifi1_server_kit.errors.install_contract_error_handlers`. The notice itself refused
    (before the announcement, past ``mail_by``) stays
    :class:`~eifi1_server_kit.legal.LegalNoticeError` (409)."""

    status_code: int = 404
    code: LegalChangeErrorCode

    def __init__(self, code: LegalChangeErrorCode) -> None:
        self.code = LegalChangeErrorCode(code)
        self.status_code = _STATUS[self.code]
        super().__init__(_DETAIL[self.code])


class LegalChangeProgress(BaseModel):
    """How far a change's mail has come: the accounts owed it now, and how many of them have a
    record. ``mailed`` counts today's recipients only, so an account deactivated since it was
    mailed leaves both numbers."""

    model_config = ConfigDict(frozen=True)

    recipients: int
    mailed: int


class LegalChangeMailStore(Protocol):
    """The record of who was mailed about which change (decision 10), on the job's or the
    request's session. ``record_sent`` is the one write, and it COMMITS: the send records each
    mail right after the transport took it and before the next goes, so a run that dies half-way
    loses no record (:func:`~eifi1_server_kit.legal.send_legal_change_mails`)."""

    async def recipients(self) -> Sequence[LegalChangeRecipient[int]]:
        """Every account the notice is owed to, by id: active, a person (never a demo), with an
        address, no deletion pending."""
        ...

    async def sent_ids(self, change_key: str) -> set[int]:
        """The accounts already mailed for ``change_key``."""
        ...

    async def record_sent(self, change_key: str, user_id: int) -> None:
        """Record one account mailed (a second record of the pair keeps the one row), and commit."""
        ...

    async def progress(self, change_key: str) -> LegalChangeProgress:
        """:class:`LegalChangeProgress` of ``change_key`` over today's recipients."""
        ...


class LegalChangeStanding(BaseModel):
    """One change of the record that has not taken effect yet, as the admin's card lists it
    (keksdose's ``AdminLegalChange``): when it is announced and takes effect, the last day its
    mail still gives 30 days' notice, whether it may be mailed today, and how far it has come."""

    #: ``<page>:<effective>``, the name the send and the record use.
    key: str
    page: LegalChangePage
    announced: date
    effective: date
    #: The last day a mail still gives 30 days' notice: ``effective`` less 30 days.
    mail_by: date
    href: str | None = None
    send: SendState
    #: The accounts owed the mail today.
    recipients: int
    #: How many of them were mailed already.
    mailed: int


class LegalChangeSendResult(BaseModel):
    """What one batch of one change did — counts, never who — and how far the change has come
    after it (keksdose's ``AdminLegalChangeSendResponse``; Kurvenschmiede's ``LegalChangesRun``
    with ``key`` for its ``change``)."""

    key: str
    sent: int
    skipped: int
    failed: int
    #: ``False`` while accounts are left to mail: call again.
    complete: bool
    stopped: StopReason
    recipients: int
    mailed: int


def send_state(change: LegalChange, today: date) -> SendState:
    """Whether ``change`` may be mailed on ``today``: the kit's own two refusals, asked before a
    request is made, so the admin's card can say why its button is off."""
    if today < change.announced:
        return "not_yet"
    if today > change.mail_by:
        return "too_late"
    return "open"


def _stopped(run: LegalChangeRun[int], limit: int | None) -> StopReason:
    """Why a batch ended. The send stops early only after failures IN A ROW, so a scattered
    failure reaches the end of the list with somebody unmailed: ``partial``."""
    if run.complete:
        return "done" if run.failed == 0 else "partial"
    return "batch" if limit is not None and run.sent + run.failed >= limit else "failures"


def _read[T](value: T | Callable[[], T]) -> T:
    return value() if callable(value) else value  # ty: ignore[invalid-explicit-return] — no T here is callable


class LegalChanges:
    """The app's changes to the terms and the privacy policy, with the mailer they go through
    (0.34). One per app, built where its settings are::

        LEGAL = LegalChanges(
            lambda: LEGAL_CHANGES,  # read at every call, so a test's own record is heard
            mailer=mailer,
            app_name="Keksdose",
            app_base_url=lambda: get_settings().app_base_url,
            today=legal_today,  # the app's own day (Zurich), through its dev clock
        )

    ``changes`` and ``app_base_url`` are values or functions answering them; ``today`` answers
    the app's day (a ``datetime`` is the kit's :class:`TypeError`). ``limit``, ``pause`` and
    ``sleep`` go to :func:`~eifi1_server_kit.legal.send_legal_change_mails` (200 a batch, two a
    second). The guard against a second batch of one change beside the first is this object's,
    so per process: across instances the record's primary key and each send's
    ``Idempotency-Key`` keep anybody from getting the mail twice."""

    def __init__(
        self,
        changes: Iterable[LegalChange] | Callable[[], Iterable[LegalChange]],
        *,
        mailer: Mailer,
        app_name: str,
        app_base_url: str | Callable[[], str],
        today: Callable[[], date],
        limit: int | None = LEGAL_CHANGE_BATCH,
        pause: float = LEGAL_CHANGE_PAUSE,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._changes = changes if callable(changes) else tuple(changes)
        self.mailer = mailer
        self.app_name = app_name
        self._app_base_url = app_base_url
        self._today = today
        self.limit = limit
        self.pause = pause
        self._sleep = sleep
        self._sending: set[str] = set()

    def changes(self) -> tuple[LegalChange, ...]:
        """The record as it is now."""
        return tuple(_read(self._changes))

    def today(self) -> date:
        """The app's day."""
        return self._today()

    def find(self, key: str) -> LegalChange | None:
        """The recorded change named ``key`` (``terms:2026-12-15``), or ``None``."""
        return next((change for change in self.changes() if change.key == key), None)

    def announcements(self) -> list[LegalChangeAnnouncement]:
        """``GET /legal/changes``: every change announced by today and not yet past its effective
        day, soonest first (:func:`~eifi1_server_kit.legal.current_announcements`)."""
        return current_announcements(self.changes(), today=self.today())

    async def standing(self, store: LegalChangeMailStore) -> list[LegalChangeStanding]:
        """Every change that has not taken effect yet (its effective day included), soonest
        first and the terms before the privacy policy, with whether it may be mailed today and
        how far it has come (keksdose's ``GET /admin/legal-changes``). Empty while nothing is
        announced."""
        today = self.today()
        upcoming = sorted(
            (change for change in self.changes() if today <= change.effective),
            key=lambda change: (change.effective, change.page != "terms"),
        )
        rows = []
        for change in upcoming:
            progress = await store.progress(change.key)
            rows.append(
                LegalChangeStanding(
                    key=change.key,
                    page=change.page,
                    announced=change.announced,
                    effective=change.effective,
                    mail_by=change.mail_by,
                    href=change.href,
                    send=send_state(change, today),
                    recipients=progress.recipients,
                    mailed=progress.mailed,
                )
            )
        return rows

    async def _batch(self, store: LegalChangeMailStore, change: LegalChange, today: date) -> LegalChangeSendResult:
        already = await store.sent_ids(change.key)
        run = await send_legal_change_mails(
            change,
            await store.recipients(),
            self.mailer,
            app_name=self.app_name,
            app_base_url=_read(self._app_base_url),
            today=today,
            already_sent=already,
            record_sent=lambda user_id: store.record_sent(change.key, user_id),
            limit=self.limit,
            pause=self.pause,
            sleep=self._sleep,
        )
        progress = await store.progress(change.key)
        return LegalChangeSendResult(
            key=change.key,
            sent=run.sent,
            skipped=run.skipped,
            failed=run.failed,
            complete=run.complete,
            stopped=_stopped(run, self.limit),
            recipients=progress.recipients,
            mailed=progress.mailed,
        )

    async def send(self, store: LegalChangeMailStore, key: str) -> LegalChangeSendResult:
        """One batch of the change named ``key`` to the next accounts that have not had it
        (keksdose's ``POST /admin/legal-changes/send``; its card calls again until the change is
        complete). Refused before anything is read or sent: :class:`LegalChangeError`
        ``legal_change_unknown`` (404) for a key the record does not hold, ``legal_change_sending``
        (409) while a batch of it runs in this process, and the kit's
        :class:`~eifi1_server_kit.legal.LegalNoticeError` (409) before the announced day or after
        ``mail_by``."""
        change = self.find(key)
        if change is None:
            raise LegalChangeError(LegalChangeErrorCode.LEGAL_CHANGE_UNKNOWN)
        if change.key in self._sending:
            raise LegalChangeError(LegalChangeErrorCode.LEGAL_CHANGE_SENDING)
        self._sending.add(change.key)
        try:
            return await self._batch(store, change, self.today())
        finally:
            self._sending.discard(change.key)

    async def send_due(self, store: LegalChangeMailStore) -> list[LegalChangeSendResult]:
        """The daily send (Kurvenschmiede's ``POST /ops/legal-changes``, kastlan's
        ``legal-change-mails`` job): one batch of every change whose mail is due today — from its
        announced day through its ``mail_by`` — in the record's order. A change outside that
        window is passed over rather than refused, so the job does not fail every day of the
        months around a change; a change whose batch runs already (the admin's button) is passed
        over too. An empty list on a day nothing is due."""
        today = self.today()
        results = []
        for change in self.changes():
            if send_state(change, today) != "open" or change.key in self._sending:
                continue
            self._sending.add(change.key)
            try:
                results.append(await self._batch(store, change, today))
            finally:
                self._sending.discard(change.key)
        return results
