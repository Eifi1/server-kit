"""The demo's accounts over the app's account table — the ``sql`` extra (0.34).

Round B of the kit inventory. keksdose (``domain/services/demo_session_service.py``: ``count_live``,
``reap_stale``, ``create_demo_session``), Kurvenschmiede (``domain/services/demo_service.py``:
``count_live``, ``reap``, ``mint``) and kastlan (``domain/services/demo_session_service.py``, the
same four names) wrote the same three queries over an account table with
:class:`~eifi1_server_kit.auth.sql.DemoAccountColumn`'s ``is_demo``. What differs is each app's
own, as hooks: whether the demo data is there (Kurvenschmiede's demo team holds its grants,
keksdose's preview budget is stamped, kastlan's demo company is active), what a fresh demo
account joins (the team, the viewer share, the company), and — keksdose's — the rows that block
deleting one.

:class:`SqlDemoAccounts` implements :class:`~eifi1_server_kit.demo.DemoAccounts` on the start's
session:

* ``count_live`` — demo accounts made at or after the cutoff;
* ``reap`` — the stale ones, the oldest first, at most ``limit``, **each in a savepoint of its
  own** (one that cannot go holds back no other, and stays: it is no longer live), then **a
  commit** when any went, so a refusal later in the start (the cap, readiness) never undoes the
  reap (:class:`~eifi1_server_kit.demo.DemoReaper`'s rule). The count is logged, never an address;
* ``mint`` — the account §5.1 describes: ``demo+<32 hex>@demo.<domain>``, a password nobody
  holds, first name "Demo" and no last name, ``is_demo``, verified, made — and last signed in — at
  the gate's instant, in the app's role; then the app's ``prepare`` hook. Flushed, never committed.

Needs the ``sql`` extra (``eifi1-server-kit[sql]``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

try:
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import class_mapper
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.demo.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

from eifi1_server_kit.auth.ports import PasswordHasher
from eifi1_server_kit.auth.sql import _new
from eifi1_server_kit.demo import DEMO_FIRST_NAME, demo_address, demo_password

__all__ = ["SqlDemoAccounts"]

logger = logging.getLogger("eifi1_server_kit.demo")


async def _delete_account(session: AsyncSession, user: Any) -> None:
    """The default deletion: the row, its rows following by the database's ``ON DELETE`` rules."""
    await session.delete(user)


class SqlDemoAccounts[UserT]:
    """:class:`~eifi1_server_kit.demo.DemoAccounts` over the app's account model (with
    ``is_demo`` and ``created_at``)::

        async def demo_accounts(session: RequestSession) -> SqlDemoAccounts[User]:
            return SqlDemoAccounts(
                session, User, domain="kurvenschmiede.app", hasher=password_hasher(), role=UserRole.MEMBER,
                ready=demo_service.is_ready, prepare=demo_service.join_demo_team,
            )

    ``domain`` is the app's own (demo addresses live on ``demo.<domain>``, which has no MX);
    ``hasher`` hashes the password nobody holds; ``role`` is the new account's. ``ready`` answers
    whether the demo data is there (on the session); ``prepare`` gives a fresh account what it
    reads (Kurvenschmiede's demo team, keksdose's viewer share and RLS user, kastlan's company);
    ``delete`` deletes one stale account — by default the row, its rows following by their
    ``ON DELETE`` rules (keksdose passes its foreign-key plan). ``extra`` are the app's own
    columns for a fresh account (keksdose's ``last_login_at`` is the kit's already)."""

    def __init__(
        self,
        session: AsyncSession,
        users: type[UserT],
        *,
        domain: str,
        hasher: PasswordHasher,
        role: str,
        ready: Callable[[AsyncSession], Awaitable[bool]],
        prepare: Callable[[AsyncSession, UserT], Awaitable[object]] | None = None,
        delete: Callable[[AsyncSession, UserT], Awaitable[object]] = _delete_account,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self._session = session
        self._users = users
        self._domain = domain
        self._hasher = hasher
        self._role = role
        self._ready = ready
        self._prepare = prepare
        self._delete = delete
        self._extra = dict(extra or {})

    async def is_ready(self) -> bool:
        return await self._ready(self._session)

    async def count_live(self, *, cutoff: datetime) -> int:
        users: Any = self._users
        query = select(func.count(users.id)).where(users.is_demo.is_(True), users.created_at >= cutoff)
        return int(await self._session.scalar(query) or 0)

    async def reap(self, *, cutoff: datetime, limit: int) -> int:
        users: Any = self._users
        stale = list(
            await self._session.scalars(
                select(users.id)
                .where(users.is_demo.is_(True), users.created_at < cutoff)
                .order_by(users.created_at, users.id)
                .limit(limit)
            )
        )
        gone = failed = 0
        for user_id in stale:
            try:
                async with self._session.begin_nested():
                    user = await self._session.get(self._users, user_id)
                    if user is None:
                        continue
                    await self._delete(self._session, user)
                    await self._session.flush()
            except Exception:  # one account's failure holds back no other
                failed += 1
                continue
            gone += 1
        if failed:
            logger.warning("demo reap: %d stale demo account(s) could not be deleted", failed)
        if gone:
            await self._session.commit()
            logger.info("demo reap: %d stale demo account(s) deleted", gone)
        return gone

    async def mint(self, *, created_at: datetime, locale: str) -> UserT:
        values: dict[str, Any] = {
            "email": demo_address(self._domain),
            "password_hash": self._hasher.hash(demo_password()),
            "first_name": DEMO_FIRST_NAME,
            "last_name": "",
            "locale": locale,
            "role": self._role,
            "is_demo": True,
            "email_verified_at": created_at,
            "created_at": created_at,
            **self._extra,
        }
        if "last_login_at" in class_mapper(self._users).attrs:
            # The start is the sign-in: its session is the only way in.
            values.setdefault("last_login_at", created_at)
        user = _new(self._users, values)
        self._session.add(user)
        await self._session.flush()
        if self._prepare is not None:
            await self._prepare(self._session, user)
            await self._session.flush()
        return user
