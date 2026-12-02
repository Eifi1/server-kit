"""The notification switches' table as SQLAlchemy declarative mixins, and the store over it — the ``sql`` extra.

Round B of the kit inventory (0.34). The three apps' tables hold the same thing under different
names: Kurvenschmiede's ``notification_preferences`` (``user_id``, ``notification_type``,
``email``), kastlan's ``notification_type_settings`` (``user_id``, ``type_id``, ``app``,
``email``) and keksdose's ``notification_preferences`` (a surrogate ``id`` beside ``user_id``,
``notification_type``, ``app``, ``push``, ``email``). So the table is a mixin per part, as
:mod:`eifi1_server_kit.teams.sql`'s are, and the app names the table:

* :class:`NotificationSwitchColumns` — ``user_id`` (a ``CASCADE`` foreign key to the accounts),
  the type's id ``VARCHAR(40)`` (:data:`~eifi1_server_kit.notifications.TYPE_ID_PATTERN`'s
  longest; its column named by ``__type_column__``, ``notification_type`` by default and
  ``type_id`` for kastlan), ``PRIMARY KEY (user_id, <type column>)`` in that order, and the
  e-mail switch, ``NULL`` when unset;
* :class:`InAppSwitchColumn` — the "in the app" switch, ``app`` (kastlan, keksdose);
* :class:`PushSwitchColumn` — the push switch, ``push`` (keksdose).

Kurvenschmiede is ``NotificationSwitchColumns`` alone, kastlan adds ``InAppSwitchColumn`` and
sets ``__type_column__ = "type_id"``; both keep their own timestamp mixin beside it and need no
migration. keksdose's surrogate key and named unique constraint are its own: it overrides
``table_args()`` and adds its ``id`` — or keeps its model, which the store reads as it is.

:class:`SqlNotificationSwitchStore` implements
:class:`~eifi1_server_kit.notifications.switches.NotificationSwitchStore` over any model with
``user_id``, ``notification_type`` and the switch attributes it has: a switch the model lacks
reads as unset, and a value for it is a :class:`ValueError`, never a write the flush leaves out.
Every write flushes and none commits.

Needs the ``sql`` extra (``eifi1-server-kit[sql]``).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, ClassVar

try:
    from sqlalchemy import Boolean, ForeignKey, PrimaryKeyConstraint, String, select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapped, declared_attr, mapped_column
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.notifications.sql needs SQLAlchemy: install the kit with its sql extra, "
        "eifi1-server-kit[sql]."
    ) from exc

from eifi1_server_kit.auth.sql import _assign, _new, _PointsAtAccounts
from eifi1_server_kit.notifications.resource import StoredSwitches

__all__ = [
    "NOTIFICATION_TYPE_WIDTH",
    "InAppSwitchColumn",
    "NotificationSwitchColumns",
    "PushSwitchColumn",
    "SqlNotificationSwitchStore",
]

#: A type id's stored width: :data:`~eifi1_server_kit.notifications.TYPE_ID_PATTERN`'s 40.
NOTIFICATION_TYPE_WIDTH = 40
#: The switches a row may hold, in the order the kit reads them.
_CHANNELS = ("app", "push", "email")


class NotificationSwitchColumns(_PointsAtAccounts):
    """One account's switches for one notification type, written only once a switch was set: a
    missing row, or a ``NULL`` switch, is the type's default. ``user_id`` is ``CASCADE``: the
    switches go with the account."""

    #: The type id's column name: ``notification_type`` (keksdose, Kurvenschmiede), or kastlan's
    #: ``type_id``. The attribute is ``notification_type`` either way.
    __type_column__: ClassVar[str] = "notification_type"

    @declared_attr
    def user_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey(cls._account_id(), ondelete="CASCADE"), nullable=False)

    @declared_attr
    def notification_type(cls) -> Mapped[str]:
        return mapped_column(cls.__type_column__, String(NOTIFICATION_TYPE_WIDTH), nullable=False)

    #: The e-mail switch; ``None``: unset, the type's default.
    email: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    @classmethod
    def table_args(cls) -> tuple[Any, ...]:
        """The primary key, the account first (the index every read by account walks); keksdose
        returns its surrogate key's unique constraint here instead."""
        return (PrimaryKeyConstraint("user_id", cls.__type_column__),)

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Any, ...]:
        return cls.table_args()


class InAppSwitchColumn:
    """The "in the app" switch (the inbox; kastlan's poller); ``None``: unset."""

    app: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class PushSwitchColumn:
    """The push switch, on its own beside ``app`` (notifications §10.2); ``None``: unset."""

    push: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class SqlNotificationSwitchStore[RowT: NotificationSwitchColumns]:
    """:class:`~eifi1_server_kit.notifications.switches.NotificationSwitchStore` over the app's
    switch model and its account model (``accounts``)::

        async def switch_store(session: RequestSession) -> SqlNotificationSwitchStore[NotificationPreference]:
            return SqlNotificationSwitchStore(session, NotificationPreference, accounts=User)

    :meth:`stored_for` reads many accounts at once, for a fan-out's ``plan_delivery``."""

    def __init__(self, session: AsyncSession, model: type[RowT], *, accounts: type[Any]) -> None:
        self._session = session
        self._model = model
        self._accounts = accounts
        self._channels = tuple(channel for channel in _CHANNELS if hasattr(model, channel))

    def _switches(self, row: RowT) -> StoredSwitches:
        return StoredSwitches(**{channel: getattr(row, channel) for channel in self._channels})

    async def _rows(self, user_ids: Collection[int]) -> list[RowT]:
        model = self._model
        return list(await self._session.scalars(select(model).where(model.user_id.in_(list(user_ids)))))

    async def stored(self, user_id: int) -> Mapping[str, StoredSwitches]:
        return {row.notification_type: self._switches(row) for row in await self._rows([user_id])}

    async def stored_for(self, user_ids: Collection[int]) -> dict[int, dict[str, StoredSwitches]]:
        """Each account's switches as set, ``{user_id: {type: StoredSwitches}}``; an account that
        never set one is absent. One query however many accounts."""
        found: dict[int, dict[str, StoredSwitches]] = {}
        if user_ids:
            for row in await self._rows(user_ids):
                found.setdefault(row.user_id, {})[row.notification_type] = self._switches(row)
        return found

    async def write(self, user_id: int, changed: Mapping[str, StoredSwitches]) -> None:
        rows = {row.notification_type: row for row in await self._rows([user_id])}
        for type_id, switches in changed.items():
            values = {
                channel: getattr(switches, channel)
                for channel in _CHANNELS
                if channel in self._channels or getattr(switches, channel) is not None
            }
            row = rows.get(type_id)
            if all(value is None for value in values.values()):
                if row is not None:
                    await self._session.delete(row)
            elif row is not None:
                _assign(row, values)
            else:
                self._session.add(_new(self._model, {"user_id": user_id, "notification_type": type_id, **values}))
        await self._session.flush()

    async def account_exists(self, user_id: int) -> bool:
        accounts = self._accounts
        return await self._session.scalar(select(accounts.id).where(accounts.id == user_id)) is not None
