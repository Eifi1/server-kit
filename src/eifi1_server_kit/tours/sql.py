"""Tour progress's table as a SQLAlchemy declarative mixin, and the store over it — the ``sql`` extra.

Kurvenschmiede's and kastlan's ``tour_completions`` column for column (KS ``domain/models/tour.py``,
KA ``domain/models/tour.py``: the same three column lines), so either app swaps its model for
this one with no migration — Alembic's comparison of its database with the mixin finds nothing
to change — and deletes its own store (KS ``tour_service.SqlTourProgressStore``, KA
``adapters/persistence/tour_progress_store.py``), which were the same upsert written twice.

* :class:`TourCompletionColumns` — ``user_id`` (a ``CASCADE`` foreign key to the accounts, half
  the primary key: the rows go with the account, a demo's when it is reaped), ``tour_id``
  ``VARCHAR(64)`` (:data:`~eifi1_server_kit.tours.TOUR_ID_PATTERN`'s longest), and
  ``completed_at``, an instant or ``NULL`` for "completed, no date known" (the wire's ``""``).
  No ``company_id``: the progress is the person's (§10.2.1).
* :class:`SqlTourProgressStore` — :class:`~eifi1_server_kit.tours.TourProgressStore` on the
  request's ``AsyncSession``: one ``INSERT … ON CONFLICT DO UPDATE`` for the upserts, so two
  tabs sending the same pending record cannot collide on the primary key, then one ``DELETE``.
  It flushes and never commits, as the port says: kastlan's ``commit=True`` flag goes, its
  route's session commits through the kit's unit of work
  (:func:`~eifi1_server_kit.database.dependencies.request_session`).

**The account table's name** comes from ``__accounts_table__`` (default ``"users"``), as in
:mod:`~eifi1_server_kit.auth.sql`. The app names the table (``__tablename__``) and writes the
migration; the column is :class:`~eifi1_server_kit.auth.sql.UtcDateTime`, which a database
sees as ``timestamptz``.

Needs the ``sql`` extra (``eifi1-server-kit[sql]``).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any

try:
    from sqlalchemy import ForeignKey, Insert, PrimaryKeyConstraint, String, delete, select
    from sqlalchemy.dialects.postgresql import insert as postgresql_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapped, declared_attr, mapped_column
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.tours.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

from eifi1_server_kit.auth.sql import UtcDateTime, _PointsAtAccounts

__all__ = ["TOUR_ID_WIDTH", "SqlTourProgressStore", "TourCompletionColumns"]

#: A tour id's stored width: :data:`~eifi1_server_kit.tours.TOUR_ID_PATTERN` allows 64.
TOUR_ID_WIDTH = 64


class TourCompletionColumns(_PointsAtAccounts):
    """One finished tour of one account (tours §10.2.1): ``(user_id, tour_id)`` is the key, in
    that order — the index every read by account walks — and ``completed_at`` ``NULL`` when no
    date is known."""

    @declared_attr
    def user_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey(cls._account_id(), ondelete="CASCADE"), nullable=False)

    tour_id: Mapped[str] = mapped_column(String(TOUR_ID_WIDTH), nullable=False)
    #: ``None``: finished, with no date known (a record migrated from an id list).
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    @classmethod
    def table_args(cls) -> tuple[Any, ...]:
        """The primary key, the account first (a mixin's foreign-key column would otherwise
        come second); a subclass with arguments of its own adds them to these."""
        return (PrimaryKeyConstraint("user_id", "tour_id"),)

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Any, ...]:
        return cls.table_args()


def _upsert(model: type[TourCompletionColumns], rows: list[dict[str, object]], dialect: str) -> Insert:
    """One ``INSERT … ON CONFLICT (user_id, tour_id) DO UPDATE SET completed_at`` for every row."""
    if dialect == "postgresql":
        pg = postgresql_insert(model).values(rows)
        return pg.on_conflict_do_update(
            index_elements=["user_id", "tour_id"], set_={"completed_at": pg.excluded.completed_at}
        )
    if dialect == "sqlite":
        lite = sqlite_insert(model).values(rows)
        return lite.on_conflict_do_update(
            index_elements=["user_id", "tour_id"], set_={"completed_at": lite.excluded.completed_at}
        )
    raise NotImplementedError(f"the tour progress store knows PostgreSQL and SQLite, not {dialect}")


class SqlTourProgressStore[RowT: TourCompletionColumns]:
    """:class:`~eifi1_server_kit.tours.TourProgressStore` over the app's model built from
    :class:`TourCompletionColumns`::

        async def tour_progress_store(session: RequestSession) -> SqlTourProgressStore[TourCompletion]:
            return SqlTourProgressStore(session, TourCompletion)

    One account's rows by ``user_id``; the router hands it the session's own account. Every
    write flushes, none commits."""

    def __init__(self, session: AsyncSession, model: type[RowT]) -> None:
        self._session = session
        self._model = model

    async def completions(self, user_id: int) -> Mapping[str, datetime | None]:
        model = self._model
        rows = await self._session.execute(select(model.tour_id, model.completed_at).where(model.user_id == user_id))
        return dict(rows.all())

    async def write(self, user_id: int, upserts: Mapping[str, datetime | None], deletes: Collection[str]) -> None:
        model = self._model
        if upserts:
            rows: list[dict[str, object]] = [
                {"user_id": user_id, "tour_id": tour_id, "completed_at": at} for tour_id, at in upserts.items()
            ]
            await self._session.execute(_upsert(model, rows, self._session.get_bind().dialect.name))
        if deletes:
            await self._session.execute(delete(model).where(model.user_id == user_id, model.tour_id.in_(list(deletes))))
        await self._session.flush()
