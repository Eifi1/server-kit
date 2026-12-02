"""Is the database the shape this build's models describe? The schema-drift check at boot.

keksdose ``infrastructure/schema_check.py`` (advisory: one ERROR line, never a refusal,
time-boxed) and Kurvenschmiede ``infrastructure/schema.py`` (``verify``: refuses to boot;
``stamp_head``) — the same idea written twice (round A of the kit inventory A7), both offered
here as one option.

A model column and its migration land together but take effect at different moments: the
models the second the code is deployed or saved (``uvicorn --reload``), the migration only
when somebody runs it. Between the two, every query against that table selects a column the
database does not have, and asyncpg says so from 200 lines down a traceback
(``UndefinedColumnError: column … does not exist``) — which names the column and reads like a
code bug, never the cause: ``alembic_version`` is revisions behind ``head``. This says that
instead, once, at boot, in one sentence naming the command to run.

* **Advisory** (keksdose's, ``refuse=False``): log the sentence at ERROR and return. For an app
  whose deployment migrates before it starts (a migrate job, an entrypoint), where a drift
  warning means a migration FAILED — worth an alert, not worth refusing to serve reads over.
* **Refusing** (Kurvenschmiede's, ``refuse=True``): raise :class:`SchemaOutOfDateError`, so a
  developer's backend a migration behind does not boot into a 500 on the first save.

Either way **not knowing stays quiet**: no ``alembic_version`` table (a schema ``create_all``
built — the test suite's), no database yet, no migration files, a check that ran out of time
(``timeout``, so a diagnostic is never why a container fails its health check). A check that
guesses is worse than none. **Behind** and **ahead** are told apart, because the advice is the
opposite: a database migrated by a checkout this one is not (a branch with a newer revision)
cannot be upgraded here, only stepped back down from that checkout — with the command the app
names (``downgrade_hint``, Kurvenschmiede's ``alembic downgrade <head>``), or in words without one.

Alembic is not a kit dependency: the app has it, and this module imports it only when it
reads the migration files. The migrations are named by their directory (``backend/alembic``,
the one holding ``versions/``), so neither ``alembic.ini`` nor ``env.py`` is read.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine

if TYPE_CHECKING:
    from alembic.script import ScriptDirectory

__all__ = [
    "MAX_LISTED",
    "MIGRATE_HINT",
    "SchemaOutOfDateError",
    "SchemaState",
    "check_schema",
    "describe_drift",
    "read_schema_state",
    "stamp_head",
]

logger = logging.getLogger("eifi1_server_kit.database")

#: The command a drift sentence names unless the app names its own (``hint=``).
MIGRATE_HINT = "alembic upgrade head"

#: Enough pending revisions to recognise the branch somebody forgot to migrate, few enough to
#: stay one log line (keksdose's).
MAX_LISTED = 10


class SchemaOutOfDateError(RuntimeError):
    """The database is not at the migration the code expects — behind it, or ahead of this
    checkout (:func:`check_schema` with ``refuse=True``). Raised at startup, never per request."""


@dataclass(frozen=True, slots=True)
class SchemaState:
    """Where the database is and where the code expects it (:func:`read_schema_state`)."""

    #: The heads of the migration graph on disk: one, unless the graph has branches.
    heads: frozenset[str]
    #: What ``alembic_version`` holds; empty for a table never stamped.
    applied: frozenset[str]
    #: The revisions between what is applied and head, oldest first; best effort.
    pending: tuple[str, ...] = ()
    #: The applied revisions the graph on disk has never heard of: migrated by newer code.
    unknown: frozenset[str] = frozenset()

    @property
    def current(self) -> bool:
        """Whether the database is at the code's head."""
        return self.applied == self.heads


def _join(revisions: Iterable[str]) -> str:
    return ", ".join(sorted(revisions)) or "(none)"


def describe_drift(
    heads: Collection[str],
    applied: Collection[str],
    pending: Sequence[str] = (),
    unknown: Collection[str] = (),
    *,
    hint: str = MIGRATE_HINT,
    downgrade_hint: str | None = None,
) -> str | None:
    """What to say about this pair, or ``None`` when they agree (keksdose's, with
    Kurvenschmiede's advice for a database ahead of the code).

    ``unknown`` is the applied revisions the graph on disk has never heard of. It has to be
    told, not inferred: being behind also puts the applied revision outside ``heads``, so a set
    difference cannot tell the two apart. ``hint`` is the command that migrates
    (``npm run dev:migrate``); it ends the sentences that advise it.

    ``downgrade_hint`` is the command that steps a database AHEAD of the code back down, run in
    the checkout that migrated it (0.34, Kurvenschmiede's)::

        downgrade_hint="cd backend && uv run alembic downgrade {head}"

    ``{head}`` becomes this build's head — the revision to step down to, which only this
    checkout knows. Without one, the sentence says it in words: a downgrade drops what the newer
    revisions added, so the kit never volunteers the command.
    """
    if set(applied) == set(heads):
        return None
    if not applied:
        return (
            f"the schema has never been migrated: alembic_version is empty and the code expects "
            f"{_join(heads)}. Run: {hint}"
        )
    if unknown:
        return (
            f"the database is at {_join(unknown)}, which is not in this build's migration graph "
            f"(head: {_join(heads)}): it was migrated by other code — a later commit, another branch, "
            f"or a deployment rolled back under a migrated database. Upgrading cannot help, because "
            f"Alembic cannot find that revision here: run the code that migrated it, or step the "
            f"database back down from that checkout."
            + (f" Run there: {downgrade_hint.replace('{head}', _join(heads))}" if downgrade_hint else "")
        )
    listed = list(pending[:MAX_LISTED])
    if len(pending) > MAX_LISTED:
        listed.append(f"… and {len(pending) - MAX_LISTED} more")
    tail = f", {len(pending)} pending: {', '.join(listed)}" if pending else ""
    return (
        f"the database is at {_join(applied)} but this build expects {_join(heads)}{tail}. "
        f"Every column added since then fails at query time (UndefinedColumnError). Run: {hint}"
    )


def _script_directory(migrations: Path | str) -> ScriptDirectory:
    """Alembic's view of the migrations directory, with no ``alembic.ini`` and no ``env.py``."""
    from alembic.script import ScriptDirectory

    return ScriptDirectory(str(migrations))


def _graph(migrations: Path | str, applied: frozenset[str]) -> tuple[frozenset[str], tuple[str, ...], frozenset[str]]:
    """The heads, the pending revisions and the applied ones the graph does not know.
    Synchronous and NOT cheap: it reads and runs every revision file."""
    script = _script_directory(migrations)
    heads = frozenset(script.get_heads())
    known = {revision.revision for revision in script.walk_revisions()}
    unknown = frozenset(applied - known)
    pending: tuple[str, ...] = ()
    if applied and not unknown:
        try:
            walk = script.iterate_revisions(tuple(heads), tuple(applied))
            pending = tuple(revision.revision for revision in reversed(list(walk)))
        except Exception:  # a name is nice to have, never worth failing on
            pending = ()
    return heads, pending, unknown


async def read_schema_state(engine: AsyncEngine, migrations: Path | str) -> SchemaState | None:
    """Where the database is and where the migrations on disk say it should be; ``None`` when
    that cannot be known — no ``alembic_version`` table (``create_all``, a fresh test
    database), no database to reach, no migration files.

    The migration files are read in a thread (``asyncio.to_thread``): building the revision map
    reads and runs every file in ``versions/``, and as a plain call it would block the event
    loop — and every request the instance serves — for as long as that takes.
    """
    if not Path(migrations).is_dir():
        logger.debug("schema check skipped: no migrations at %s", migrations)
        return None
    try:
        async with engine.connect() as connection:
            rows = await connection.execute(text("SELECT version_num FROM alembic_version"))
            applied = frozenset(str(row[0]) for row in rows)
    except Exception:
        logger.debug("schema check skipped: no alembic_version to read", exc_info=True)
        return None
    heads, pending, unknown = await asyncio.to_thread(_graph, migrations, applied)
    return SchemaState(heads=heads, applied=applied, pending=pending, unknown=unknown)


async def check_schema(
    engine: AsyncEngine,
    migrations: Path | str,
    *,
    refuse: bool = False,
    timeout: float | Literal["default"] | None = "default",
    hint: str = MIGRATE_HINT,
    downgrade_hint: str | None = None,
    log: logging.Logger | None = None,
) -> str | None:
    """Say so once if the database is not at the migrations' head; refuse to boot on it with
    ``refuse=True``. The sentence, or ``None`` when the database is current or cannot be read.

    keksdose's, advisory, as a task so a cold start never waits on it::

        app.state.schema_check = asyncio.create_task(check_schema(engine, BACKEND / "alembic"))

    Kurvenschmiede's, refusing, awaited in the lifespan before the first request::

        await check_schema(engine, BACKEND / "alembic", refuse=True, hint="npm run dev:migrate",
                           downgrade_hint="cd backend && uv run alembic downgrade {head}")

    * **Advisory** — the sentence at ERROR on ``log`` (the kit's ``eifi1_server_kit.database``
      unless given), as ``"Database schema is out of date: …"``; never raises.
    * **Refusing** — :class:`SchemaOutOfDateError` with the sentence.
    * ``hint`` and ``downgrade_hint`` are :func:`describe_drift`'s: the command for a database
      behind the code, and the one (``{head}`` in it this build's head) for one ahead of it.
    * **Bounded** by ``timeout`` seconds, connection included (``None``: unbounded). Out of time
      is not knowing: quiet when advisory, a WARNING when refusing, which then lets the boot go
      on — a check that guesses is worse than none. The default is 5 s when advisory and
      unbounded when refusing (0.34, Kurvenschmiede): a cold database that answers slowly is
      the very case a refusing check exists for, and 5 s let such a boot serve it stale.
    * **No database to reach** is not knowing either: the boot goes on (Marcel: an app works on
      without its database), said at WARNING when refusing, by the error's class only — its
      text may carry the URL (0.34; before, it was skipped without a word).
    """
    out = log or logger
    seconds = (None if refuse else 5.0) if timeout == "default" else timeout

    async def read() -> SchemaState | Literal["unreachable"] | None:
        try:
            async with engine.connect():
                pass
        except Exception as error:
            (out.warning if refuse else out.debug)(
                "schema check skipped: the database is unreachable (%s)", type(error).__name__
            )
            return "unreachable"
        return await read_schema_state(engine, migrations)

    try:
        found = await asyncio.wait_for(read(), timeout=seconds)
    except TimeoutError:
        (out.warning if refuse else out.debug)("schema check skipped: it took longer than %s s", seconds)
        return None
    except Exception:
        # A broken migration tree, or alembic not installed: not this check's to report.
        out.debug("schema check skipped", exc_info=True)
        return None
    if found is None or found == "unreachable":
        return None
    state = found
    drift = describe_drift(
        state.heads, state.applied, state.pending, state.unknown, hint=hint, downgrade_hint=downgrade_hint
    )
    if drift is None:
        return None
    if refuse:
        raise SchemaOutOfDateError(f"The database schema is out of date: {drift}")
    out.error("Database schema is out of date: %s", drift)
    return drift


def stamp_head(connection: Connection, migrations: Path | str) -> None:
    """Record, on this connection and in its transaction, that the database is at the head —
    what ``alembic stamp head`` writes (Kurvenschmiede's)::

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            await connection.run_sync(stamp_head, BACKEND / "alembic")

    For a database ``create_all`` has just built from the models, which are the head by
    definition: unstamped, the next ``alembic upgrade head`` starts at the first revision and
    fails on a table that is already there. Not ``command.stamp``, which runs ``env.py`` — and an
    ``env.py`` that calls ``asyncio.run`` cannot start inside a loop that is already running.
    """
    from alembic.runtime.migration import MigrationContext

    context: Any = MigrationContext.configure(connection)
    context.stamp(_script_directory(migrations), "head")
