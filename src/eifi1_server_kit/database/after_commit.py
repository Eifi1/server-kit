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

:func:`owe_before_commit` (0.34, Kurvenschmiede's ask) is the step that must still ask the
database, so it cannot wait for the commit, and must ask it LAST, so it cannot run at the write:
which of the keys this transaction let go does a row still name, once every write is in?
``before_commit`` fires for a SAVEPOINT's release too, and Kurvenschmiede's own listener asked
there: a key let go inside a savepoint released inside another that then rolled back was
"unnamed" at the release and its file deleted after the outer commit — under the row the
rollback restored. So a step runs only at the outermost commit, after a flush, and a savepoint's
rollback drops the steps owed inside it, as for :func:`owe`.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.util import await_only

__all__ = ["Send", "Step", "owe", "owe_before_commit", "owe_on_rollback"]

logger = logging.getLogger("eifi1_server_kit.database")

_OWED = "eifi1_server_kit.database.owed"
_OWED_ON_ROLLBACK = "eifi1_server_kit.database.owed_on_rollback"
_OWED_BEFORE_COMMIT = "eifi1_server_kit.database.owed_before_commit"
_STEPS_SESSION = "eifi1_server_kit.database.steps_session"

#: Gets every item owed to it in one transaction, as one list, in the order they were owed.
type Send[T] = Callable[[list[T]], Awaitable[None]]

#: Gets the session and every item owed to it in one transaction, as one list, before the
#: outermost commit (:func:`owe_before_commit`).
type Step[T] = Callable[[AsyncSession, list[T]], Awaitable[None]]

#: One owed item: who gets it, the item, and the savepoint it was owed in (``None`` outside one).
type _Owed = tuple[Send[Any], Any, SessionTransaction | None]
type _OwedStep = tuple[Step[Any], Any, SessionTransaction | None]

#: How many times the steps may owe more steps before the commit gives up on them (SQLAlchemy's
#: own guard for flushes that keep flushing is 100).
_STEP_ROUNDS = 100


def _owing[F](session: AsyncSession, key: str, send: F, items: tuple[Any, ...]) -> Session | None:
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


def owe_before_commit[T](session: AsyncSession, step: Step[T], *items: T) -> None:
    """Hand ``session`` and ``items`` to ``step`` just before this session's OUTERMOST commit,
    after its last flush; drop them if it, or the savepoint they were owed in, rolls back
    (Kurvenschmiede's object store: which of the keys let go does a row still name?)::

        async def purge_unnamed(session: AsyncSession, keys: list[str]) -> None:  # module-level
            named = set((await session.scalars(select(Attachment.key).where(Attachment.key.in_(keys)))).all())
            owe(session, purge, *sorted(set(keys) - named))  # the deletes wait for the commit

        await session.delete(attachment)
        owe_before_commit(session, purge_unnamed, attachment.key)

    * **The outermost commit only.** A savepoint's release runs nothing: the transaction can
      still roll the savepoint's writes back, or name the key again. The step sees everything
      the transaction did, savepoints and all, and may run SQL on ``session`` and :func:`owe`
      what waits for the commit.
    * **The savepoint rule** is :func:`owe`'s: a savepoint's rollback drops the steps owed inside
      it, the outermost transaction's end without a commit drops them all.
    * **One list per step**, in the order owed — so ``step`` should be module-level, as
      :func:`owe`'s ``send``. Steps owed while the steps run, run too.
    * **A step is part of the write**: one that raises fails the commit, and the unit of work
      rolls back. Unlike :func:`owe`'s ``send``, nothing has happened yet that it could not undo.
      The step that raised and those after it stay owed, so a commit tried again runs them.

    The outermost ``SessionTransaction`` committed while a savepoint is still open
    (``begin_nested()`` left open inside ``async with session.begin()``) fires ``before_commit``
    only while the savepoint is the innermost transaction, so no step can run: they are dropped
    with an ERROR naming them. ``session.commit()`` releases the savepoints first and runs them.
    """
    sync_session = _owing(session, _OWED_BEFORE_COMMIT, step, items)
    if sync_session is None:
        return
    sync_session.info[_STEPS_SESSION] = session
    if not event.contains(sync_session, "before_commit", _run_steps):
        event.listen(sync_session, "before_commit", _run_steps)
        event.listen(sync_session, "after_soft_rollback", _drop_steps_inside)
        event.listen(sync_session, "after_commit", _steps_never_ran)
        event.listen(sync_session, "after_transaction_end", _drop_steps_at_end)


def _run_steps(sync_session: Session) -> None:
    if sync_session.get_nested_transaction() is not None:
        return  # a savepoint is released: what it owed is the outer transaction's now
    for _round in range(_STEP_ROUNDS):
        owed: list[_OwedStep] = sync_session.info.pop(_OWED_BEFORE_COMMIT, None) or []
        if not owed:
            return  # a later transaction that owed no step: its listeners are still there
        session: AsyncSession = sync_session.info[_STEPS_SESSION]
        sync_session.flush()
        batches: dict[Step[Any], list[Any]] = {}
        for step, item, _savepoint in owed:
            batches.setdefault(step, []).append(item)
        done: set[Step[Any]] = set()
        for step, items in batches.items():
            try:
                await_only(step(session, items))
            except BaseException:
                # The commit fails here; what did not run stays owed, ahead of what the steps
                # that ran owed, for a commit tried again — a rollback drops it all.
                again = [entry for entry in owed if entry[0] not in done]
                sync_session.info[_OWED_BEFORE_COMMIT] = again + (sync_session.info.get(_OWED_BEFORE_COMMIT) or [])
                raise
            done.add(step)
    raise RuntimeError(
        f"the steps owed before the commit kept owing more steps ({_STEP_ROUNDS} rounds): "
        + ", ".join(_name(entry[0]) for entry in sync_session.info.get(_OWED_BEFORE_COMMIT) or [])
    )


def _drop_steps_inside(sync_session: Session, previous_transaction: SessionTransaction) -> None:
    if not previous_transaction.nested:
        return  # the outermost transaction's end drops them all
    owed: list[_OwedStep] = sync_session.info.get(_OWED_BEFORE_COMMIT) or []
    sync_session.info[_OWED_BEFORE_COMMIT] = [entry for entry in owed if not _inside(entry[2], previous_transaction)]


def _steps_never_ran(sync_session: Session) -> None:
    if sync_session.get_nested_transaction() is not None:
        return  # a savepoint was released
    owed: list[_OwedStep] = sync_session.info.pop(_OWED_BEFORE_COMMIT, None) or []
    if owed:
        logger.error(
            "the transaction committed while a savepoint was still open, so the steps owed before "
            "its commit never ran: %s",
            ", ".join(sorted({_name(entry[0]) for entry in owed})),
        )


def _drop_steps_at_end(sync_session: Session, ended: SessionTransaction) -> None:
    if ended.parent is None:
        sync_session.info.pop(_OWED_BEFORE_COMMIT, None)
        sync_session.info.pop(_STEPS_SESSION, None)


def _name(work: Callable[..., Any]) -> str:
    return f"{getattr(work, '__module__', '?')}.{getattr(work, '__qualname__', type(work).__qualname__)}"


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
            logger.exception("settling the transaction: %s failed", _name(send))
