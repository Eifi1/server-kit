"""The legal change's layer 2 (0.34): the record with its mailer, the admin's standing and batch,
the daily send — keksdose's, Kurvenschmiede's and kastlan's services as one."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from eifi1_server_kit.legal import LegalChangeAnnouncement, LegalNoticeError
from eifi1_server_kit.legal.service import (
    LegalChangeError,
    LegalChangeErrorCode,
    LegalChangeProgress,
    LegalChanges,
    LegalChangeSendResult,
    send_state,
)
from eifi1_server_kit.legal.testing import InMemoryLegalChangeMails, check_legal_change_mail_store
from tests.legal._world import LATE, LATER, PRIVACY, RECORD, TERMS, TODAY, Mailer, legal_for, people, store_of


def test_the_record_is_read_at_every_call() -> None:
    current = [TERMS]
    legal = LegalChanges(
        lambda: current, mailer=Mailer(), app_name="App", app_base_url="https://app.example", today=lambda: TODAY
    )
    assert legal.changes() == (TERMS,)
    current = [TERMS, PRIVACY]
    assert legal.find(PRIVACY.key) is PRIVACY and legal.find("terms:1999-01-01") is None
    assert legal.today() == TODAY
    assert legal_for(Mailer()).changes() == RECORD, "a tuple is kept as it is"


def test_the_in_app_list_is_the_kits() -> None:
    assert legal_for(Mailer()).announcements() == [
        LegalChangeAnnouncement(page="privacy", effective=date(2026, 12, 20)),
        TERMS.announcement,
        PRIVACY.announcement,
    ]


def test_the_send_state_is_the_notice_s_window() -> None:
    assert send_state(TERMS, TODAY) == "open"
    assert send_state(TERMS, TERMS.announced) == "open" and send_state(TERMS, TERMS.mail_by) == "open"
    assert send_state(LATER, TODAY) == "not_yet"
    assert send_state(LATE, TODAY) == "too_late"


async def test_the_standing_lists_what_is_not_in_effect_soonest_first() -> None:
    store = store_of(1, 2, 3, rows={(TERMS.key, 1), (TERMS.key, 99)})
    rows = await legal_for(Mailer()).standing(store)
    assert [(row.key, row.send) for row in rows] == [
        (LATE.key, "too_late"),
        (TERMS.key, "open"),
        (PRIVACY.key, "open"),
        (LATER.key, "not_yet"),
    ]
    terms = rows[1]
    assert (terms.announced, terms.effective, terms.mail_by) == (TERMS.announced, TERMS.effective, TERMS.mail_by)
    assert (terms.recipients, terms.mailed) == (3, 1), "an account no longer owed is not counted"
    assert rows[2].href == "/privacy?v=2"
    on_its_day = await legal_for(Mailer(), today=lambda: LATE.effective).standing(store)
    assert LATE.key in [row.key for row in on_its_day], "its effective day included"


async def test_a_batch_mails_the_rest_and_records_each_as_it_goes() -> None:
    mailer = Mailer()
    store = store_of(1, 2, 3, rows={(TERMS.key, 2)})
    result = await legal_for(mailer).send(store, TERMS.key)
    assert result == LegalChangeSendResult(
        key=TERMS.key, sent=2, skipped=1, failed=0, complete=True, stopped="done", recipients=3, mailed=3
    )
    assert [to for to, _kind, _key in mailer.sent] == ["person1@example.org", "person3@example.org"]
    assert mailer.sent[0][1] == "legal_change"
    assert mailer.sent[0][2] == f"legal_change:kurvenschmiede.app:{TERMS.key}:1"
    assert store.commits == 2, "each record committed before the next mail"


async def test_a_batch_says_why_it_stopped() -> None:
    partial = await legal_for(Mailer(refuse={"person2@example.org"})).send(store_of(1, 2, 3), TERMS.key)
    assert (partial.complete, partial.stopped, partial.failed, partial.mailed) == (True, "partial", 1, 2)
    batch = await legal_for(Mailer(), limit=2).send(store_of(1, 2, 3), TERMS.key)
    assert (batch.complete, batch.stopped, batch.sent) == (False, "batch", 2)
    everyone = {f"person{n}@example.org" for n in range(1, 8)}
    failures = await legal_for(Mailer(refuse=everyone)).send(store_of(*range(1, 8)), TERMS.key)
    assert (failures.complete, failures.stopped, failures.failed) == (False, "failures", 5)
    unlimited = await legal_for(Mailer(refuse=everyone), limit=None).send(store_of(*range(1, 8)), TERMS.key)
    assert unlimited.stopped == "failures"


async def test_the_admin_s_send_is_refused_before_anything_is_read() -> None:
    legal, store = legal_for(Mailer()), store_of(1, 2)
    with pytest.raises(LegalChangeError) as unknown:
        await legal.send(store, "terms:1999-01-01")
    assert unknown.value.code is LegalChangeErrorCode.LEGAL_CHANGE_UNKNOWN and unknown.value.status_code == 404
    with pytest.raises(LegalNoticeError):
        await legal.send(store, LATER.key)
    with pytest.raises(LegalNoticeError):
        await legal.send(store, LATE.key)
    assert store.rows == set() and store.commits == 0


async def test_one_batch_of_a_change_at_a_time() -> None:
    mailer = Mailer()
    mailer.gate = asyncio.Event()
    legal, store = legal_for(mailer, record=(TERMS, LATER)), store_of(1, 2)
    first = asyncio.create_task(legal.send(store, TERMS.key))
    await mailer.started.wait()
    with pytest.raises(LegalChangeError) as sending:
        await legal.send(store, TERMS.key)
    assert sending.value.code is LegalChangeErrorCode.LEGAL_CHANGE_SENDING and sending.value.status_code == 409
    assert str(sending.value) == "This change's mail is already being sent"
    assert await legal.send_due(store) == [], "the daily send passes over a change being sent"
    mailer.gate.set()
    assert (await first).complete
    second = await legal.send(store, TERMS.key)
    assert (second.sent, second.skipped) == (0, 2)


async def test_the_daily_send_mails_every_change_that_is_due() -> None:
    mailer = Mailer()
    store = store_of(1, 2)
    results = await legal_for(mailer).send_due(store)
    assert [(result.key, result.sent) for result in results] == [(PRIVACY.key, 2), (TERMS.key, 2)]
    assert len(mailer.sent) == 4
    assert await legal_for(mailer).send_due(store) == [
        LegalChangeSendResult(
            key=key, sent=0, skipped=2, failed=0, complete=True, stopped="done", recipients=2, mailed=2
        )
        for key in (PRIVACY.key, TERMS.key)
    ]
    assert await legal_for(mailer, record=(LATER, LATE)).send_due(store) == [], "nothing due: nothing read"


async def test_the_base_url_may_be_read_at_every_send() -> None:
    mailer = Mailer()
    await legal_for(mailer, app_base_url=lambda: "https://staging.example.org").send(store_of(1), TERMS.key)
    assert mailer.sent[0][2] == f"legal_change:staging.example.org:{TERMS.key}:1"


async def test_the_fake_keeps_the_contract() -> None:
    store = InMemoryLegalChangeMails(people(1, 2, 3))
    await check_legal_change_mail_store(store, owed=[1, 2, 3], not_owed=[9])
    assert store.commits == 4
    await check_legal_change_mail_store(store, owed=[1, 2])


async def test_the_suite_needs_two_owed_accounts() -> None:
    with pytest.raises(ValueError, match="two accounts"):
        await check_legal_change_mail_store(InMemoryLegalChangeMails(people(1)), owed=[1, 1])


class _CountsEveryone(InMemoryLegalChangeMails):
    """A store whose progress counts records of accounts no longer owed."""

    async def progress(self, change_key: str) -> LegalChangeProgress:
        return LegalChangeProgress(recipients=len(self.accounts), mailed=len(await self.sent_ids(change_key)))


async def test_the_suite_names_a_broken_promise() -> None:
    with pytest.raises(AssertionError, match="no longer owed is not counted"):
        await check_legal_change_mail_store(_CountsEveryone(people(1, 2)), owed=[1, 2], not_owed=[9])
