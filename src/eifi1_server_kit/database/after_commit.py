"""Work owed once a session's transaction COMMITS, and never if it rolls back — across savepoints.

keksdose ``infrastructure/after_commit.py`` (``owe``, ``owe_on_rollback``; audit 2026-10-30
LD-12 and 2026-11-22 IV-9), round A of the kit inventory (A6). What waits for the commit: the
files of a deleted row (an object delete is not transactional, so before the commit a rollback
would leave a row naming a file that is gone), a mail about a filed report, a notification —
nobody hears about a write that did not happen. keksdose had three copies of this queue and
they drifted; Kurvenschmiede has two more (``email.send_after_commit``,
``object_store.forget_after_commit``), each with its own listener and without the savepoint
rule below.

:func:`owe` parks items on the session's ``info`` with the savepoint they were owed in, and one
set of session listeners settles the queue. Two SQLAlchemy facts decide how:

* ``after_soft_rollback`` fires for a SAVEPOINT's rollback too. That savepoint undoes only its
  own writes; the transaction around it still commits. So it drops only what was owed inside
  it (or in a savepoint within it) — dropping everything silenced keksdose's admins about a
  report that was filed — and only the outermost transaction's end without a commit drops it
  all.
* ``after_commit`` fires for a SAVEPOINT's RELEASE too, while the outer transaction can still
  roll back. Sending there purged files and rang phones about rows a later rollback restored,
  so a release sends nothing: ``get_nested_transaction()`` is still the released savepoint
  while the event runs, and is ``None`` only at the outermost commit.

The outermost transaction's end without a commit is ``after_transaction_end``, not the
rollback event, because a COMMIT that fails at the database (a lost connection, a deferred
check) and a session closed with its transaction open both discard the writes without a
rollback event. Owing begins a transaction when none is open (it connects nothing), so a
rollback right after always has something to end.

The listeners are module-level functions so ``event.contains`` recognises them: a session that
owes many times registers one set. ``await_only`` reaches the event loop from the sync ORM
event inside the greenlet ``AsyncSession.commit()`` runs in. The unit of work
(:func:`~eifi1_server_kit.database.unit_of_work`, the request's session) is what commits, so
the work owed in a route goes out when the route's commit lands.

:func:`owe_on_rollback` is the mirror image, for work a write did BEFORE the commit and that
only the commit makes right: a file saved to the object store for a row of this transaction.
It runs when the savepoint it was owed in rolls back, or when the outermost transaction ends
without having committed; the outermost commit drops it, a savepoint's release keeps it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.util import await_only

__all__ = ["Send", "owe", "owe_on_rollback"]

logger = logging.getLogger("eifi1_server_kit.database")

_OWED = "eifi1_server_kit.database.owed"
_OWED_ON_ROLLBACK = "eifi1_server_kit.database.owed_on_rollback"

#: Gets every item owed to it in one transaction, as one list, in the order they were owed.
type Send[T] = Callable[[list[T]], Awaitable[None]]

#: One owed item: who gets it, the item, and the savepoint it was owed in (``None`` outside one).
type _Owed = tuple[Send[Any], Any, SessionTransaction | None]


def _owing(session: AsyncSession, key: str, send: Send[Any], items: tuple[Any, ...]) -> Session | None:
    """Park ``items`` under ``key``; the sync session, or ``None`` when there was nothing to owe."""
    if not items:
        return None
    sync_session = session.sync_session
    if not sync_session.in_transaction():
        # Owed before any SQL ran: without a transaction a rollback would end nothing, and the
        # items would wait for the NEXT commit. Beginning one connects nothing.
        sync_session.begin()
    savepoint = sync_session.get_nested_transaction()
    sync_session.info.setdefault(key, []).extend((send, item, savepoint) for item in items)
    return sync_session


def owe[T](session: AsyncSession, send: Send[T], *items: T) -> None:
    """Hand ``items`` to ``send`` once this session's transaction commits; drop them if it, or
    the savepoint they were owed in, rolls back::

        async def purge(keys: list[str]) -> None:  # module-level: one batch per transaction
            await purge_objects(store, keys, reason="delete_invoice")

        await session.delete(invoice)
        owe(session, purge, invoice.file_key)

    The items owed to one ``send`` in one transaction reach it as ONE list, so a purge stays one
    batch — which is why ``send`` should be a module-level function, not a closure made per
    call. It runs after the commit, so it handles its own failures item by item; one that
    escapes is logged and never raised into a commit that has already happened.
    """
    sync_session = _owing(session, _OWED, send, items)
    if sync_session is not None and not event.contains(sync_session, "after_commit", _send_owed):
        event.listen(sync_session, "after_commit", _send_owed)
        event.listen(sync_session, "after_soft_rollback", _drop_owed_inside)
        event.listen(sync_session, "after_transaction_end", _drop_owed_at_end)


def _send_owed(sync_session: Session) -> None:
    if sync_session.get_nested_transaction() is not None:
        return  # a savepoint was released: what it owed is the outer transaction's now
    _send(sync_session.info.pop(_OWED, None) or [])


def _drop_owed_inside(sync_session: Session, previous_transaction: SessionTransaction) -> None:
    if not previous_transaction.nested:
        return  # the outermost transaction's end drops it all
    owed: list[_Owed] = sync_session.info.get(_OWED) or []
    sync_session.info[_OWED] = [entry for entry in owed if not _inside(entry[2], previous_transaction)]


def _drop_owed_at_end(sync_session: Session, ended: SessionTransaction) -> None:
    if ended.parent is None:
        # The outermost transaction ended. After a commit the queue is already empty; after a
        # rollback, a failed commit or a close, its items would tell of nothing that happened.
        sync_session.info.pop(_OWED, None)


def owe_on_rollback[T](session: AsyncSession, send: Send[T], *items: T) -> None:
    """Hand ``items`` to ``send`` if this session's transaction ends without committing, or once
    the savepoint they were owed in rolls back; drop them when it commits::

        await store.put(key, data)          # before the commit: not transactional
        owe_on_rollback(session, purge, key)  # gone again unless the row naming it commits
        session.add(Invoice(file_key=key))

    The same contract for ``send`` as :func:`owe`: module-level, one list per transaction, its
    own failures logged and never raised into the rollback.
    """
    sync_session = _owing(session, _OWED_ON_ROLLBACK, send, items)
    if sync_session is not None and not event.contains(sync_session, "after_commit", _forgive_owed):
        event.listen(sync_session, "after_commit", _forgive_owed)
        event.listen(sync_session, "after_soft_rollback", _send_owed_inside)
        event.listen(sync_session, "after_transaction_end", _send_owed_at_end)


def _forgive_owed(sync_session: Session) -> None:
    if sync_session.get_nested_transaction() is None:
        sync_session.info.pop(_OWED_ON_ROLLBACK, None)


def _send_owed_inside(sync_session: Session, previous_transaction: SessionTransaction) -> None:
    if not previous_transaction.nested:
        return  # the outermost transaction's end sends it all
    owed: list[_Owed] = sync_session.info.get(_OWED_ON_ROLLBACK) or []
    sync_session.info[_OWED_ON_ROLLBACK] = [entry for entry in owed if not _inside(entry[2], previous_transaction)]
    _send([entry for entry in owed if _inside(entry[2], previous_transaction)])


def _send_owed_at_end(sync_session: Session, ended: SessionTransaction) -> None:
    if ended.parent is None:
        _send(sync_session.info.pop(_OWED_ON_ROLLBACK, None) or [])


def _inside(savepoint: SessionTransaction | None, ancestor: SessionTransaction) -> bool:
    while savepoint is not None:
        if savepoint is ancestor:
            return True
        savepoint = savepoint.parent
    return False


def _send(owed: list[_Owed]) -> None:
    batches: dict[Send[Any], list[Any]] = {}
    for send, item, _savepoint in owed:
        batches.setdefault(send, []).append(item)
    for send, items in batches.items():
        try:
            await_only(send(items))
        except Exception:
            # Settling a transaction must not fail over its follow-up work.
            logger.exception(
                "settling the transaction: %s.%s failed",
                getattr(send, "__module__", "?"),
                getattr(send, "__qualname__", type(send).__qualname__),
            )
