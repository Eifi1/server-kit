"""Rotation: re-seal every stored value under the ring's current key, as a job the app runs.

Kurvenschmiede ``reencrypt.py`` (step 2d), and kastlan ``encrypt_at_rest.py``'s start-up pass
and ``check_data_key``. **Rotating takes two deploys, then this run** (keksdose, 0.37):

1. add the new key AFTER the current one and deploy — every instance opens it, none seals with
   it yet;
2. once every instance runs that ring, move the new key FIRST, the old one after it, and deploy;
   then run :func:`rotate`;
3. take the old key off once :func:`key_status` counts none under it.

Never the new key straight to the front: while a deploy rolls out, or wherever an instance reads
the ring when it starts (Cloud Run's ``latest`` secret), an instance on the new ring seals under a
key that one still on the old ring cannot open, and that value fails there
(:class:`~eifi1_server_kit.at_rest.DecryptionError`). Until the run, dropping the old key makes
every value it sealed unreadable — :func:`key_status` says how many that still is.

**The same run moves an app onto the ring.** A value in a legacy format (kastlan's ``enc1:``,
the seal's ``enc:v1:``) is not under the current key either: with its reader on the ring
(``legacy=``), the rotation opens it and seals it in the ring's envelope. Once the status counts
no ``(legacy)`` value, the reader comes off.

**A page at a time, only what is stale.** Each column is walked by its primary key in pages of
``batch``, each page in a transaction of its own (``transaction``: the app's unit of work —
``database.unit_of_work``, or kastlan's with its row-level-security bypass), and a page holds
only the values whose header is not the current key's — compared in SQL on the first bytes, so
nothing else is read and no value opened that needs nothing. Values are read and written raw,
beside the column's type, so one that does not open stops the run with its table, column and row.
Idempotent: a second run finds nothing to do.

**A write made while it runs is kept** (Kurvenschmiede's third plan, F31): every write-back is a
compare-and-set on the value that was read, so one the app changed in between — under the new
key already — is left as the app wrote it and counted as skipped. A second run re-seals what is
still stale.

**A column whose seal still writes the box's ``enc:v1:`` is held back** (0.35): a
:class:`~eifi1_server_kit.at_rest.sql.SealedColumn` with ``writes="secret_box"`` — built by
:meth:`RingSeal.column <eifi1_server_kit.at_rest.formats.RingSeal.column>` in release N of the
move onto the ring — is neither re-sealed nor counted, in a run or a dry run: re-sealed in
``ring:v1:``, its values would be lost to a rollback to the release before. :class:`Rotation`
names it in ``held_back`` with the reason, :func:`rotation_command` prints that, and
:func:`key_status` still counts its values ``(legacy)``: the rotation N+1 has to run. Flipping
the seal to ``writes="ring"`` (N+1) rotates the same column list.

:func:`rotation_command` is the command line around it (``--new-key``, ``--status``,
``--dry-run``), for an app's ``python -m <app>.reencrypt``, and tells a ring function that takes
``writes`` whether the run writes (:class:`RingForRun`, 0.37); :func:`stored_key_problems` is
kastlan's start-up proof that the ring opens what is stored.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol, TextIO, cast

from eifi1_server_kit.at_rest.ring import (
    _VERSION_BYTE,
    TEXT_PREFIX,
    DecryptionError,
    KeyRing,
    KeyRingError,
    _header,
    key_id_of,
    new_key_entry,
)
from eifi1_server_kit.at_rest.sql import SealedColumn
from eifi1_server_kit.database import DatabaseUnreachableError

try:
    from sqlalchemy import CursorResult, LargeBinary, Text, func, literal, not_, select, tuple_, type_coerce
    from sqlalchemy import update as sql_update
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql.elements import ColumnElement
    from sqlalchemy.types import TypeEngine
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.at_rest.rotation needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

__all__ = [
    "BATCH",
    "HELD_FOR_ROLLBACK",
    "LEGACY",
    "RingForRun",
    "Rotation",
    "RotationDatabase",
    "Transaction",
    "key_status",
    "rotate",
    "rotation_command",
    "stored_key_problems",
]

#: Rows read, re-sealed and written back per transaction.
BATCH = 200
#: :func:`key_status`'s name for values in no envelope of the ring: a legacy format, or garbage.
#: Parenthesised, so no key id is ever spelt the same.
LEGACY = "(legacy)"
#: The longest header: the bytes form's two bytes and a 32-character id; the text form's prefix,
#: an id and its colon.
_HEADER_READ = max(2 + 32, len(TEXT_PREFIX) + 32 + 1)

#: A transaction of its own, committed when the block ends cleanly: the app's unit of work.
type Transaction = Callable[[], AbstractAsyncContextManager[AsyncSession]]


#: Why a column with ``writes="secret_box"`` is held back: :attr:`Rotation.held_back`'s answer.
HELD_FOR_ROLLBACK = (
    'its seal still writes enc:v1: (writes="secret_box"), so a rollback to the release before opens every '
    'value; it rotates once the seal writes "ring"'
)


@dataclass(frozen=True)
class Rotation:
    """What a run did, per column (``table.column``): values re-sealed (``moved``; with
    ``dry_run``, the values that would be), values the app changed between the read and the
    write-back, left as written (``skipped``), and the columns not touched at all, each with the
    reason (``held_back``, 0.35: a seal that still writes the box's ``enc:v1:``,
    :data:`HELD_FOR_ROLLBACK`). A held-back column is 0 in ``moved`` and ``skipped``."""

    moved: dict[str, int]
    skipped: dict[str, int]
    held_back: dict[str, str] = field(default_factory=dict)

    @property
    def total_moved(self) -> int:
        return sum(self.moved.values())

    @property
    def total_skipped(self) -> int:
        return sum(self.skipped.values())


def _storage(entry: SealedColumn) -> TypeEngine[Any]:
    """The type the column is stored as, text or bytes — not the sealing type over it."""
    return Text() if entry.stored_as == "text" else LargeBinary()


def _raw(entry: SealedColumn) -> ColumnElement[Any]:
    """The column as stored, beside its type: no value is opened on the way out."""
    return type_coerce(entry.table.c[entry.column], _storage(entry))


def _stored(entry: SealedColumn, value: bytes | str) -> ColumnElement[Any]:
    return literal(value, _storage(entry))


def _marker(entry: SealedColumn, kid: str | None) -> bytes | str:
    """The first bytes of a value under ``kid``, or of any value in the ring's envelope."""
    if entry.stored_as == "text":
        return TEXT_PREFIX if kid is None else f"{TEXT_PREFIX}{kid}:"
    return _VERSION_BYTE if kid is None else _header(kid)


def _starts_with(entry: SealedColumn, marker: bytes | str) -> ColumnElement[bool]:
    return func.substr(_raw(entry), 1, len(marker)) == _stored(entry, marker)


def _primary_key(entry: SealedColumn) -> list[Any]:
    return list(entry.table.primary_key.columns)


async def _stale_page(
    session: AsyncSession, entry: SealedColumn, current: str, after: tuple[Any, ...] | None, batch: int
) -> list[tuple[tuple[Any, ...], bytes | str]]:
    key = _primary_key(entry)
    raw = _raw(entry)
    query = (
        select(*key, raw)
        .where(raw.is_not(None), not_(_starts_with(entry, _marker(entry, current))))
        .order_by(*key)
        .limit(batch)
    )
    if after is not None:
        query = query.where(
            tuple_(*key) > tuple_(*(literal(value, column.type) for value, column in zip(after, key, strict=True)))
        )
    rows = (await session.execute(query)).all()
    return [(tuple(row[: len(key)]), row[len(key)]) for row in rows]


def _reseal(ring: KeyRing, entry: SealedColumn, key: tuple[Any, ...], value: bytes | str) -> bytes | str:
    context = entry.context_for(key)
    try:
        plain = ring.open(value, context)
    except DecryptionError as exc:
        raise DecryptionError(f"{entry.label}, row {key!r}: {exc}") from exc
    return ring.seal_text(plain, context) if entry.stored_as == "text" else ring.seal(plain, context)


async def _write_back(
    session: AsyncSession, entry: SealedColumn, ring: KeyRing, page: list[tuple[tuple[Any, ...], bytes | str]]
) -> tuple[int, int]:
    moved = skipped = 0
    key_columns = _primary_key(entry)
    for key, value in page:
        statement = (
            sql_update(entry.table)
            .where(*(column == part for column, part in zip(key_columns, key, strict=True)))
            .where(_raw(entry) == _stored(entry, value))
            .values({entry.column: _stored(entry, _reseal(ring, entry, key, value))})
        )
        result = cast("CursorResult[Any]", await session.execute(statement))
        if result.rowcount:
            moved += 1
        else:
            skipped += 1
    return moved, skipped


async def _count(session: AsyncSession, entry: SealedColumn, *conditions: ColumnElement[bool]) -> int:
    query = select(func.count()).select_from(entry.table).where(_raw(entry).is_not(None), *conditions)
    return int((await session.execute(query)).scalar_one())


async def rotate(
    transaction: Transaction,
    ring: KeyRing,
    columns: Iterable[SealedColumn],
    *,
    batch: int = BATCH,
    dry_run: bool = False,
) -> Rotation:
    """Re-seal every value of ``columns`` not under ``ring.current`` (or in a legacy format)::

        rotation = await rotate(database.unit_of_work, active_ring(), sealed_columns(Base.metadata))

    ``dry_run`` counts them and writes nothing. A value that does not open raises
    :class:`~eifi1_server_kit.at_rest.DecryptionError` naming the column and the row; the pages
    before it stay committed, and a second run goes on from there. A column whose seal still
    writes the box's ``enc:v1:`` (``writes="secret_box"``) is held back, in a run and a dry run
    alike: its values stay as they are, and :attr:`Rotation.held_back` says why.
    """
    if batch < 1:
        raise ValueError("a page holds at least one row")
    moved: dict[str, int] = {}
    skipped: dict[str, int] = {}
    held_back: dict[str, str] = {}
    for entry in columns:
        moved[entry.label] = skipped[entry.label] = 0
        if entry.writes == "secret_box":
            held_back[entry.label] = HELD_FOR_ROLLBACK
            continue
        stale = not_(_starts_with(entry, _marker(entry, ring.current)))
        if dry_run:
            async with transaction() as session:
                moved[entry.label] = await _count(session, entry, stale)
            continue
        after: tuple[Any, ...] | None = None
        while True:
            async with transaction() as session:
                page = await _stale_page(session, entry, ring.current, after, batch)
                if not page:
                    break
                after = page[-1][0]
                done, missed = await _write_back(session, entry, ring, page)
            moved[entry.label] += done
            skipped[entry.label] += missed
    return Rotation(moved=moved, skipped=skipped, held_back=held_back)


async def key_status(
    transaction: Transaction, ring: KeyRing, columns: Iterable[SealedColumn]
) -> dict[str, Counter[str]]:
    """How many stored values are under each key, column by column (``table.column`` →
    ``Counter({kid: count})``); :data:`LEGACY` counts the values in no envelope of the ring.

    The ring's keys are counted in SQL; for the rest only each value's first bytes are read and
    the id taken from them — a key that left the ring is still named. No value is opened.
    """
    answer: dict[str, Counter[str]] = {}
    for entry in columns:
        counts: Counter[str] = Counter()
        async with transaction() as session:
            for kid in ring.key_ids:
                if found := await _count(session, entry, _starts_with(entry, _marker(entry, kid))):
                    counts[kid] = found
            others = select(func.substr(_raw(entry), 1, _HEADER_READ)).where(
                _raw(entry).is_not(None), *(not_(_starts_with(entry, _marker(entry, kid))) for kid in ring.key_ids)
            )
            for (head,) in (await session.execute(others)).all():
                counts[key_id_of(head) or LEGACY] += 1
        answer[entry.label] = counts
    return answer


async def stored_key_problems(transaction: Transaction, ring: KeyRing, columns: Iterable[SealedColumn]) -> list[str]:
    """Does the ring open what is stored? Sentences for the startup gate, ``[]`` when it does
    (kastlan's ``check_data_key``, for a ring)::

        problems += await stored_key_problems(database.unit_of_work, ring, sealed_columns(Base.metadata))
        check_startup(problems, deployed=deployed)

    Per column: every key a value is under that is not on the ring, by name and count; and ONE
    value per key on the ring (and one legacy value) opened — a wrong key under the right id is
    caught before the revision takes traffic, not at the first read. A query per key and column:
    for a few columns at every start (kastlan's five), or in the migrate job for many.
    """
    problems: list[str] = []
    for entry in columns:
        status = (await key_status(transaction, ring, [entry]))[entry.label]
        for kid, count in status.items():
            if kid != LEGACY and kid not in ring.key_ids:
                problems.append(
                    f"{count} value(s) in {entry.label} are sealed under the key {kid!r}, not on {ring.name}"
                )
                continue
            sample = (
                not_(_starts_with(entry, _marker(entry, None)))
                if kid == LEGACY
                else _starts_with(entry, _marker(entry, kid))
            )
            key = _primary_key(entry)
            async with transaction() as session:
                row = (await session.execute(select(*key, _raw(entry)).where(sample).limit(1))).first()
            if row is None:  # deleted since it was counted
                continue
            try:
                ring.open(row[len(key)], entry.context_for(tuple(row[: len(key)])))
            except DecryptionError as exc:
                problems.append(f"{ring.name} does not open {entry.label}: {exc}")
    return problems


class RotationDatabase(Protocol):
    """What :func:`rotation_command` needs of the app's database: the kit's
    :class:`~eifi1_server_kit.database.Database` is one."""

    def unit_of_work(self) -> AbstractAsyncContextManager[AsyncSession]: ...

    async def ensure_reachable(self, *, hint: str = "") -> None: ...

    async def dispose(self) -> None: ...


class RingForRun(Protocol):
    """A ring function :func:`rotation_command` tells whether the run writes (0.37, keksdose):
    ``writes`` is ``True`` for the run itself, ``False`` for ``--status`` and ``--dry-run``,
    which change nothing. keksdose refuses a run that would re-seal a deployed database under
    the repository's development ring, and still lets both look::

        def ring_for_run(*, writes: bool) -> KeyRing:
            if writes and not local_database() and key_ring_is_shipped(active_ring_spec(), (DEV_DATA_KEYS,)):
                raise KeyRingError("KEKSDOSE_DATA_KEYS holds only the repository's keys: …")  # exit 1
            return active_ring()

    ``writes`` is the command's own reading of its flags, abbreviations included, so the app
    parses ``argv`` no second time. A function without a ``writes`` parameter is called with
    nothing, as before.
    """

    def __call__(self, *, writes: bool) -> KeyRing: ...


def _takes_writes(ring: Callable[..., KeyRing]) -> bool:
    """Whether the app's ring function takes ``writes`` by keyword (:class:`RingForRun`): by that
    name only, so a function of ``**kwargs`` that passes them on is called with nothing, as
    before 0.37."""
    try:
        parameter = inspect.signature(ring).parameters.get("writes")
    except TypeError, ValueError:  # a callable whose signature Python cannot read
        return False
    return parameter is not None and parameter.kind in {
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    }


def _ring_for(ring: Callable[[], KeyRing] | RingForRun, *, writes: bool) -> KeyRing:
    if _takes_writes(ring):
        return cast("RingForRun", ring)(writes=writes)
    return cast("Callable[[], KeyRing]", ring)()


def _parser(prog: str | None, variable: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        # The steps as written: argparse would run them into one paragraph.
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            f"Re-seal every value under the current key of {variable}, its first.\n"
            "\n"
            "Rotating takes two deploys, never one:\n"
            "  1. add the new key (--new-key) AFTER the current one and deploy: every\n"
            "     instance opens it, none seals with it yet;\n"
            "  2. once every instance runs that, move it FIRST and deploy; then run this;\n"
            "  3. take the old key off once --status counts none under it.\n"
            "A new key put first at once lets an instance seal under a key that an\n"
            "instance still on the old ring cannot open."
        ),
    )
    parser.add_argument(
        "--new-key",
        nargs="?",
        const="",
        metavar="KID",
        help=(
            f"print a fresh kid:base64key entry for {variable} (the id k<YYYYMMDD> unless given), to add "
            "AFTER the current key, and touch nothing"
        ),
    )
    parser.add_argument("--status", action="store_true", help="count the values under each key, change nothing")
    parser.add_argument("--dry-run", action="store_true", help="say what would be re-sealed, change nothing")
    return parser


async def _command(
    *,
    status: bool,
    dry_run: bool,
    ring: KeyRing,
    columns: Sequence[SealedColumn],
    database: RotationDatabase,
    hint: str,
    out: TextIO,
) -> None:
    try:
        await database.ensure_reachable(hint=hint)
        if status:
            for label, counts in (await key_status(database.unit_of_work, ring, columns)).items():
                spread = ", ".join(f"{kid} {count}" for kid, count in sorted(counts.items())) or "empty"
                print(f"{label:45} {spread}", file=out)
            print(f"\nThe current key is {ring.current!r}.", file=out)
            return
        rotation = await rotate(database.unit_of_work, ring, columns, dry_run=dry_run)
        for label, count in rotation.moved.items():
            if count:
                print(f"{label:45} {count}", file=out)
        for label, reason in rotation.held_back.items():
            print(f"{label:45} held back: {reason}", file=out)
        verb = "would be re-sealed" if dry_run else "re-sealed"
        print(f"\n{rotation.total_moved} value(s) {verb} under {ring.current!r}.", file=out)
        if rotation.total_skipped:
            print(
                f"{rotation.total_skipped} value(s) were changed by the app while this ran and were kept as written. "
                "Run it again to re-seal any still under an old key.",
                file=out,
            )
    finally:
        await database.dispose()


def rotation_command(
    argv: Sequence[str] | None = None,
    *,
    ring: Callable[[], KeyRing] | RingForRun,
    columns: Callable[[], Iterable[SealedColumn]],
    database: Callable[[], RotationDatabase],
    variable: str,
    hint: str = "",
    prog: str | None = None,
    out: TextIO | None = None,
) -> int:
    """The command line around :func:`rotate` (Kurvenschmiede's ``python -m
    kurvenschmiede.reencrypt``), the exit status as its answer::

        # <app>/reencrypt.py
        def main() -> int:
            return rotation_command(
                ring=active_ring,
                columns=lambda: sealed_columns(Base.metadata),
                database=lambda: Database(get_settings(), hide_parameters=True),
                variable="KURVENSCHMIEDE_DATA_KEYS",
                hint="Run once: npm run db:setup",
                prog="python -m kurvenschmiede.reencrypt",
            )

        if __name__ == "__main__":
            raise SystemExit(main())

    ``--new-key [KID]`` prints a fresh ring entry and touches nothing (no ring, no database);
    ``--status`` counts the values per key; ``--dry-run`` says what a run would re-seal; with
    neither, the run. Exit **0** done; **1** the database unreachable, the ring unreadable, or a
    value that does not open (the sentence on stderr); **2** a bad flag (argparse's). ``ring``,
    ``columns`` and ``database`` are called only when needed, so ``--new-key`` works with nothing
    configured.

    ``ring`` may take ``writes`` by keyword (:class:`RingForRun`, 0.37): it is told whether this
    run writes — ``False`` for ``--status`` and ``--dry-run`` — and may refuse only a run that
    would (a :class:`~eifi1_server_kit.at_rest.KeyRingError`, exit 1). A function that takes
    nothing is called with nothing, as before.
    """
    args = _parser(prog, variable).parse_args(argv)
    stream = out or sys.stdout
    try:
        if args.new_key is not None:
            print(new_key_entry(args.new_key or None), file=stream)
            return 0
        asyncio.run(
            _command(
                status=args.status,
                dry_run=args.dry_run,
                ring=_ring_for(ring, writes=not (args.status or args.dry_run)),
                columns=list(columns()),
                database=database(),
                hint=hint,
                out=stream,
            )
        )
    except (KeyRingError, DecryptionError, DatabaseUnreachableError) as exc:
        print(f"\n{exc}\n", file=sys.stderr)
        return 1
    return 0
