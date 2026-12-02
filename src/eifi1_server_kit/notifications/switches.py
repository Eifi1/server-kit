"""The account's notification switches, stored: the port, and the settings and unsubscribe flows (0.34).

Round B of the kit inventory. keksdose (``notification_preferences_service``), Kurvenschmiede
(``notification_service.settings_of`` / ``update_settings`` / ``unsubscribe``) and kastlan
(``NotificationSettingsService``) each wrote the same four routes over a table of switches:
``GET`` and ``PATCH /notifications/settings`` and the two one-click unsubscribes. The rules were
the kit's already (:func:`~eifi1_server_kit.notifications.resolve_switches`,
:func:`~eifi1_server_kit.notifications.apply_switches_patch`,
:func:`~eifi1_server_kit.notifications.read_unsubscribe_token`); the storage and the flows were
written three times. Layer 2, no FastAPI, no SQLAlchemy:

* :class:`NotificationSwitchStore` — one account's stored switches, by type: a type never
  touched has no row (its defaults apply), and a type whose every switch is unset again loses its
  row, so a changed default reaches it (keksdose's and kastlan's rule). The table is
  ``eifi1_server_kit.notifications.sql``; the fake and the contract suite
  ``eifi1_server_kit.notifications.testing``.
* :class:`NotificationSwitches` — the flows over it and the app's registry: the ``GET``'s
  switches, the ``PATCH``'s write, and the one-click way out — the token's type's e-mail off, or
  every e-mail switch, answered the same whether anything changed or the account still exists.

The routes are ``eifi1_server_kit.notifications.settings_router`` (the ``fastapi`` extra).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

from eifi1_server_kit.notifications.errors import UnsubscribeTokenError
from eifi1_server_kit.notifications.registry import NotificationTypes
from eifi1_server_kit.notifications.resource import (
    StoredSwitches,
    TypeSwitches,
    TypeSwitchesPatch,
    apply_switches_patch,
    resolve_switches,
)
from eifi1_server_kit.notifications.unsubscribe import read_unsubscribe_token

__all__ = ["NotificationSwitchStore", "NotificationSwitches", "UnsubscribeSecret", "Unsubscribed"]

#: The app's unsubscribe secret as its settings hold it: text, bytes, a ``SecretStr``, or unset.
type UnsubscribeSecret = str | bytes | SecretStr | None


class NotificationSwitchStore(Protocol):
    """One account's switches, by notification type, on the request's session. Every write
    flushes and none commits."""

    async def stored(self, user_id: int) -> Mapping[str, StoredSwitches]:
        """``{type id: StoredSwitches}`` of every type the account set a switch of; a type it
        never touched is absent."""
        ...

    async def write(self, user_id: int, changed: Mapping[str, StoredSwitches]) -> None:
        """Store each type's new switches; a type whose switches are all unset (``None``) loses
        its row. Flushes, never commits."""
        ...

    async def account_exists(self, user_id: int) -> bool:
        """Whether the account is still there: a one-click unsubscribe of an erased account
        writes nothing and answers the same."""
        ...


class Unsubscribed(BaseModel):
    """What a valid token did, ``POST /notifications/unsubscribe/{token}``'s answer
    (Kurvenschmiede's): ``these`` — that type's e-mail off — or ``all``. The same whatever there
    was to switch and whether the account still exists, so it says nothing about anybody."""

    model_config = ConfigDict(frozen=True)

    stopped: Literal["these", "all"]


def _secret_value(secret: UnsubscribeSecret) -> str | bytes | None:
    return secret.get_secret_value() if isinstance(secret, SecretStr) else secret


class NotificationSwitches:
    """The settings and unsubscribe flows over the app's :class:`NotificationSwitchStore` and its
    whole registry (``registry``: every type the app has; the account's narrowing,
    :meth:`~eifi1_server_kit.notifications.NotificationTypes.receivable`, is passed per call)::

        switches = NotificationSwitches(store, TYPES)
        answer = await switches.update(user.id, receivable_types(user), body.types)
    """

    def __init__(self, store: NotificationSwitchStore, registry: NotificationTypes) -> None:
        self.store = store
        self.registry = registry

    async def switches(self, user_id: int, types: NotificationTypes) -> dict[str, TypeSwitches]:
        """The ``GET``'s ``types``: every type of ``types`` (the account's registry) in its order,
        an unset switch as the type's default."""
        return resolve_switches(types, await self.store.stored(user_id))

    async def update(
        self, user_id: int, types: NotificationTypes, patch: Mapping[str, TypeSwitchesPatch | None] | None
    ) -> dict[str, TypeSwitches]:
        """Write the ``PATCH``'s ``types`` (settings §6.1: a type left out keeps, a type's or a
        switch's ``null`` resets it) and answer every type as the ``GET`` does. A type ``types``
        does not hold, or a channel the type does not offer, is the kit's 422 before anything is
        written (:func:`~eifi1_server_kit.notifications.apply_switches_patch`)."""
        stored = await self.store.stored(user_id)
        changed = apply_switches_patch(types, stored, patch)
        if changed:
            await self.store.write(user_id, changed)
        return resolve_switches(types, {**stored, **changed})

    async def stop_emails(self, user_id: int, *, type_id: str | None = None) -> None:
        """Turn the e-mail switch off: of ``type_id``, or with ``None`` of every type that sends
        mail (notifications §3.6). A type the registry no longer has, or one that sends no mail,
        is skipped; the other switches keep their values. An account that is gone is left alone."""
        offered = [item.id for item in self.registry if item.email is not None]
        wanted = offered if type_id is None else [item for item in offered if item == type_id]
        if not wanted or not await self.store.account_exists(user_id):
            return
        stored = await self.store.stored(user_id)
        changed = apply_switches_patch(self.registry, stored, {item: TypeSwitchesPatch(email=False) for item in wanted})
        await self.store.write(user_id, changed)

    async def unsubscribe(self, secret: UnsubscribeSecret, token: str, *, every: bool = False) -> Unsubscribed:
        """The one-click way out (§3.6): the token's type's e-mail off, or with ``every`` all of
        the account's notification e-mail. A token that does not verify — or no secret, under
        which no token can be the app's — is
        :class:`~eifi1_server_kit.notifications.UnsubscribeTokenError` (400
        ``unsubscribe_invalid``); a valid one is answered the same whatever it changed. Account
        mail (a reset, a verification) has no switch and keeps coming."""
        key = _secret_value(secret)
        if not key:
            raise UnsubscribeTokenError()
        claim = read_unsubscribe_token(key, token)
        # The MAC covers the claim, and the app signs its integer ids: anything else is a token of
        # another app sharing the secret, and changes nothing here.
        if claim.user_id.isdecimal():
            await self.stop_emails(int(claim.user_id), type_id=None if every else claim.type_id)
        return Unsubscribed(stopped="all" if every else "these")
