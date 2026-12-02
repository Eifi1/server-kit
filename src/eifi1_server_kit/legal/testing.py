"""A fake :class:`~eifi1_server_kit.legal.service.LegalChangeMailStore` for the kit's and the apps'
tests, and the port's contract suite (0.34).

No database: the accounts owed the notice in a list, the record in a set of ``(change_key,
user_id)``, and every commit counted, so a test sees each record was committed as it went.
:func:`check_legal_change_mail_store` holds any store to the port — the fake, the kit's
:class:`~eifi1_server_kit.legal.sql.SqlLegalChangeMails`, an app's own.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection, Iterable, Sequence

from eifi1_server_kit.legal import LegalChangeRecipient
from eifi1_server_kit.legal.service import LegalChangeMailStore, LegalChangeProgress

__all__ = ["InMemoryLegalChangeMails", "check_legal_change_mail_store"]


class InMemoryLegalChangeMails:
    """``legal_change_mails`` in memory: ``accounts`` are the recipients, ``rows`` the record,
    ``commits`` how often :meth:`record_sent` committed (once per record, as the port says)."""

    def __init__(
        self, accounts: Iterable[LegalChangeRecipient[int]] = (), *, rows: Iterable[tuple[str, int]] = ()
    ) -> None:
        self.accounts: list[LegalChangeRecipient[int]] = list(accounts)
        self.rows: set[tuple[str, int]] = set(rows)
        self.commits = 0

    async def recipients(self) -> Sequence[LegalChangeRecipient[int]]:
        return sorted(self.accounts, key=lambda account: account.user_id)

    async def sent_ids(self, change_key: str) -> set[int]:
        return {user_id for key, user_id in self.rows if key == change_key}

    async def record_sent(self, change_key: str, user_id: int) -> None:
        self.rows.add((change_key, user_id))
        self.commits += 1

    async def progress(self, change_key: str) -> LegalChangeProgress:
        owed = {account.user_id for account in self.accounts}
        return LegalChangeProgress(recipients=len(owed), mailed=len(owed & await self.sent_ids(change_key)))


def _check(condition: bool, promise: str) -> None:
    if not condition:
        raise AssertionError(f"LegalChangeMailStore: {promise}")


async def check_legal_change_mail_store(
    store: LegalChangeMailStore, *, owed: Collection[int], not_owed: Collection[int] = ()
) -> None:
    """Does the app's record keep the port's promises? Raises :class:`AssertionError` naming the
    first that fails (0.34).

    ``owed`` are two or more existing accounts the notice is owed to (active, a person, with an
    address); ``not_owed`` existing accounts it is not (deactivated, a demo, a deletion pending).
    The check records under fresh keys of its own, so it runs twice on one database."""
    if len(set(owed)) < 2:
        raise ValueError("check_legal_change_mail_store needs two accounts the notice is owed to")
    first, second, *_ = sorted(owed)
    token = secrets.token_hex(4)
    key, other_key = f"terms:check-{token}", f"privacy:check-{token}"

    recipients = await store.recipients()
    ids = [recipient.user_id for recipient in recipients]
    _check(set(owed) <= set(ids), "recipients: every account the notice is owed to")
    _check(not set(not_owed) & set(ids), "recipients: never a deactivated, demo or leaving account")
    _check(ids == sorted(ids) and len(ids) == len(set(ids)), "recipients: each once, by id")
    _check(all(recipient.email for recipient in recipients), "recipients: each with an address")
    _check(await store.sent_ids(key) == set(), "sent_ids: a change nobody was mailed about answers none")
    before = await store.progress(key)
    _check(before == LegalChangeProgress(recipients=len(ids), mailed=0), "progress: every recipient, none mailed")

    await store.record_sent(key, first)
    await store.record_sent(key, first)
    await store.record_sent(other_key, second)
    _check(await store.sent_ids(key) == {first}, "record_sent: one row per pair, a second record keeps it")
    _check(await store.sent_ids(other_key) == {second}, "sent_ids: by change")
    _check(
        await store.progress(key) == LegalChangeProgress(recipients=len(ids), mailed=1),
        "progress: the recipients mailed for this change",
    )
    if not_owed:
        await store.record_sent(key, next(iter(not_owed)))
        _check(
            (await store.progress(key)).mailed == 1, "progress: a record of an account no longer owed is not counted"
        )
