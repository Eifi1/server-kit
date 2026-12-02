"""The legal change's record as a SQLAlchemy declarative mixin, and the store over it — the ``sql`` extra.

keksdose's, Kurvenschmiede's and kastlan's ``legal_change_mails`` (0.34, round B of the kit
inventory; KD ``domain/models/legal_change_mail.py``, KS and KA ``domain/models/legal_change.py``):
one row per (change, account), written right after the transport took that account's mail and
kept as the proof the notice the terms promise went out.

* :class:`LegalChangeMailColumns` — ``change_key`` ``VARCHAR(40)``
  (:attr:`~eifi1_server_kit.legal.LegalChange.key`, ``terms:2026-12-15``) and ``user_id`` (a
  ``CASCADE`` foreign key to the accounts, indexed: an erased account is owed nothing), the
  primary key in that order, and ``sent_at`` (the application's ``utc_now``, which the store
  always writes itself: no default in the database since 0.34.1, so an app that decides every
  default in its model — Kurvenschmiede's migration ``0025`` — needs no migration and no
  override). Kurvenschmiede's table to the column; keksdose's ``change_key`` is
  ``VARCHAR(32)`` and kastlan's ``user_id`` has no index of its own, so each either overrides
  the one attribute in its model or lets its next migration widen the column or add the
  index. Their ``DEFAULT now()``, written by their own migrations, may stay: neither compares
  server defaults, and nothing of the kit's reads it.
* :class:`SqlLegalChangeMails` — :class:`~eifi1_server_kit.legal.service.LegalChangeMailStore`
  over the app's model and its account model: the recipients (active, never a demo, with an
  address, no deletion pending — the columns the account model has), the ids mailed, the record
  (``INSERT … ON CONFLICT DO NOTHING``, then **commit**: the one commit, the send's own rule),
  and the progress in one statement (keksdose's).

**The account table's name** comes from ``__accounts_table__`` (default ``"users"``), as in
:mod:`~eifi1_server_kit.auth.sql`. No RLS: the rows are the install's, as keksdose's comment
has it, and only the send reads and writes them.

Needs the ``sql`` extra (``eifi1-server-kit[sql]``).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

try:
    from sqlalchemy import ColumnElement, ForeignKey, Insert, String, func, select
    from sqlalchemy.dialects.postgresql import insert as postgresql_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapped, declared_attr, mapped_column
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.legal.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

from eifi1_server_kit.auth.sql import UtcDateTime, _PointsAtAccounts
from eifi1_server_kit.clock import utc_now
from eifi1_server_kit.legal import LegalChangeRecipient
from eifi1_server_kit.legal.service import LEGAL_CHANGE_KEY_WIDTH, LegalChangeProgress

__all__ = ["LegalChangeMailColumns", "SqlLegalChangeMails"]


class LegalChangeMailColumns(_PointsAtAccounts):
    """One account mailed about one change: ``(change_key, user_id)`` is the key."""

    #: ``<page>:<effective>``, as :attr:`~eifi1_server_kit.legal.LegalChange.key` writes it.
    change_key: Mapped[str] = mapped_column(String(LEGAL_CHANGE_KEY_WIDTH), primary_key=True)

    @declared_attr
    def user_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey(cls._account_id(), ondelete="CASCADE"), primary_key=True, index=True)

    #: When the transport took the mail: the store writes it (and an ORM insert gets
    #: ``utc_now``); no ``server_default``, so the model alone decides it (0.34.1).
    sent_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utc_now, nullable=False)


def _record(model: type[LegalChangeMailColumns], values: dict[str, Any], dialect: str) -> Insert:
    """The record's ``INSERT … ON CONFLICT DO NOTHING``: a second record of the pair keeps the row."""
    if dialect == "postgresql":
        return postgresql_insert(model).values(values).on_conflict_do_nothing()
    if dialect == "sqlite":
        return sqlite_insert(model).values(values).on_conflict_do_nothing()
    raise NotImplementedError(f"the legal change store knows PostgreSQL and SQLite, not {dialect}")


class SqlLegalChangeMails[RowT: LegalChangeMailColumns]:
    """:class:`~eifi1_server_kit.legal.service.LegalChangeMailStore` over the app's record model
    (:class:`LegalChangeMailColumns`) and its account model (``accounts``,
    :class:`~eifi1_server_kit.auth.sql.AccountColumns`)::

        store = SqlLegalChangeMails(session, LegalChangeMail, accounts=User)

    The recipients are :meth:`owed`'s accounts by id; an app with a system account of its own
    (Kurvenschmiede's examples' owner, inactive anyway) subclasses and narrows :meth:`owed`."""

    def __init__(self, session: AsyncSession, model: type[RowT], *, accounts: type[Any]) -> None:
        self._session = session
        self._model = model
        self._accounts = accounts

    def owed(self) -> list[ColumnElement[bool]]:
        """The ``WHERE`` clauses of an account the notice is owed to: active, with an address,
        and — where the model has the columns — no demo and no deletion pending."""
        accounts = self._accounts
        clauses: list[ColumnElement[bool]] = [accounts.is_active.is_(True), accounts.email != ""]
        if (demo := getattr(accounts, "is_demo", None)) is not None:
            clauses.append(demo.is_(False))
        if (deletion := getattr(accounts, "deletion_requested_at", None)) is not None:
            clauses.append(deletion.is_(None))
        return clauses

    async def recipients(self) -> Sequence[LegalChangeRecipient[int]]:
        accounts = self._accounts
        rows = await self._session.execute(
            select(accounts.id, accounts.email, accounts.locale).where(*self.owed()).order_by(accounts.id)
        )
        return [LegalChangeRecipient(user_id, email, locale) for user_id, email, locale in rows.all()]

    async def sent_ids(self, change_key: str) -> set[int]:
        model = self._model
        return set(await self._session.scalars(select(model.user_id).where(model.change_key == change_key)))

    async def record_sent(self, change_key: str, user_id: int) -> None:
        values = {"change_key": change_key, "user_id": user_id, "sent_at": utc_now()}
        await self._session.execute(_record(self._model, values, self._session.get_bind().dialect.name))
        await self._session.commit()

    async def progress(self, change_key: str) -> LegalChangeProgress:
        model, accounts = self._model, self._accounts
        owed = select(accounts.id).where(*self.owed()).subquery()
        mailed = select(model.user_id).where(model.change_key == change_key, model.user_id == owed.c.id).exists()
        total, done = (
            await self._session.execute(select(func.count(), func.count().filter(mailed)).select_from(owed))
        ).one()
        return LegalChangeProgress(recipients=total, mailed=done)
