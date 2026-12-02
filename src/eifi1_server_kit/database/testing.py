"""A pytest plugin for an app's tests on PostgreSQL: a database per worker, dropped safely, and
never the developer's own.

Round A of the kit inventory (A11): Staunlabor ``tests/conftest.py`` (the reference: the
per-worker database, the orphan sweep, the drop without ``WITH (FORCE)``) and
``tests/api/test_migrations.py``, Kurvenschmiede ``tests/conftest.py`` and
``tests/api/test_migrations.py`` (the run token, the sweep's pattern, the models-equal-migrations
test, no revision importing the app), keksdose ``tests/conftest.py`` (no test may open the
developer's database) and kastlan's (a skipped database test as a failure in the gate) — four
copies, which had drifted. Load it from the app's root ``conftest.py``::

    pytest_plugins = ["eifi1_server_kit.database.testing"]


    @pytest.fixture(scope="session")
    def postgres_maintenance_url() -> str:  # the role needs CREATEDB; never the development database
        return postgres_url_or_skip(os.environ.get("STAUNLABOR_TEST_DATABASE_URL", DEFAULT_TEST_URL))


    @pytest.fixture(scope="session")
    def postgres_metadata() -> MetaData:
        return Base.metadata

**A database per worker and run** (:func:`worker_database_name`): ``<stem>_<worker>_p<pid>``,
built beside the maintenance database, the models' schema in it (``create_all``), dropped at
the end. The worker (pytest-xdist's ``gw0``, else ``master``) keeps parallel workers apart; the
pid keeps two runs on one machine apart — a narrow ``-k`` run beside a full gate used to drop
the gate's database under it — and tells a crashed run's database (its pid gone, swept by the
next run) from a live one's. ``postgres_database`` empties every table and restarts every
sequence before a test: DELETE, not TRUNCATE, a fraction of the cost on tables of a few rows.
Since 0.34 it also drops the tables a test built that the models do not declare (an
``alembic_version`` a schema-check test made, which every later test in the worker would boot
against), and it empties on ONE engine and connection per worker, kept on an event loop of the
plugin's own, rather than an engine, a connection and a loop per test (Kurvenschmiede measured
91 ms a test against 82 with its own fixture, which emptied on the test's engine).

**Dropping without ``WITH (FORCE)``** (:func:`drop_database`, Staunlabor's fix): FORCE ends
every session on the database, an autovacuum worker's too — which runs as the bootstrap
superuser, so the test role may not signal it, and the drop failed intermittently under a full
gate's load. A plain ``DROP`` asks an autovacuum worker to stop by itself and waits for it; only
the role's own leftovers (a crashed run's connections) are ended first, which the role may do,
and a drop refused as "being accessed by other users" is tried again. The refusal is recognised
by its SQLSTATE (55006), not by asyncpg's class: through SQLAlchemy's asyncpg dialect the
exception is the dialect's own, asyncpg's only behind it (Kurvenschmiede's finding).

**No test opens the developer's database** (keksdose's dev #543: a job's own session, built
from the developer's settings, stamped fossils into the real ``app_settings`` for days): while
the plugin is loaded, every connection to a PostgreSQL database other than the maintenance
database, a database of this suite's shape or one the app allows
(``postgres_allowed_databases``) is refused before it opens, with :class:`ForeignDatabaseError`.
Other engines (an app's SQLite unit tests) pass.

**Models equal migrations** (Staunlabor's and Kurvenschmiede's, which the README's account
layer asks of every app): :func:`schema_differences` (Alembic's comparison, server defaults
and types included), :func:`migration_chain_problems` (one head, one line) and
:func:`revisions_importing` (no revision imports the app it has to outlive), on the
``postgres_empty_database`` fixture. Alembic is the app's, imported only by these three.

**Without a database**: the default ``postgres_maintenance_url`` reads
``EIFI1_TEST_POSTGRES_URL`` and skips the tests that need it when unset — unless
``EIFI1_REQUIRE_POSTGRES=1`` (kastlan's ``KASTLAN_REQUIRE_INTEGRATION``: the gate and CI), which
fails them instead, so a suite that skipped its database tests never reports green.
:func:`postgres_url_or_skip` is that rule for an app's own variable.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    import pytest
except ImportError as exc:  # pragma: no cover - a test helper, loaded by pytest
    raise ImportError("eifi1_server_kit.database.testing is a pytest plugin: it needs pytest.") from exc
from sqlalchemy import Connection, MetaData, event, inspect, make_url, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

__all__ = [
    "DDL_LOCK",
    "OBJECT_IN_USE",
    "REQUIRE_VARIABLE",
    "RUN_TOKEN",
    "URL_VARIABLE",
    "WORKER_DATABASE",
    "ForeignDatabaseError",
    "build_schema",
    "create_database",
    "drop_database",
    "empty_tables",
    "maintenance",
    "migration_chain_problems",
    "only_test_databases",
    "owner_is_gone",
    "postgres_allowed_databases",
    "postgres_database",
    "postgres_empty_database",
    "postgres_maintenance_url",
    "postgres_metadata",
    "postgres_stem",
    "postgres_url_or_skip",
    "postgres_worker_id",
    "postgres_worker_url",
    "refuse_foreign_databases",
    "revisions_importing",
    "schema_differences",
    "sqlstate",
    "sweep_orphans",
    "with_database",
    "worker_database_name",
]

#: The maintenance database's URL when the app does not override ``postgres_maintenance_url``.
URL_VARIABLE = "EIFI1_TEST_POSTGRES_URL"
#: ``1`` turns "no database, skipped" into a failure: the gate's and CI's setting.
REQUIRE_VARIABLE = "EIFI1_REQUIRE_POSTGRES"
#: This process's token in every database name it builds: unique across concurrent runs, and
#: answerable afterwards — a crashed run's database names a pid that is gone.
RUN_TOKEN = f"p{os.getpid()}"
#: The names :func:`worker_database_name` builds, read back by the sweep: the stem, the worker,
#: an optional role (a word, then digits: ``migrations0034``), the run token.
WORKER_DATABASE = re.compile(r"^(?P<stem>.+)_(?:gw\d+|master)(?:_[a-z]+\d*)?_p(?P<pid>\d+)$")
#: Serialises CREATE and DROP DATABASE across the workers: PostgreSQL refuses to copy
#: ``template1`` while another session copies it, which eight workers starting at once meet.
DDL_LOCK = 7402119
#: PostgreSQL's SQLSTATE for "database … is being accessed by other users".
OBJECT_IN_USE = "55006"

_NAME = re.compile(r"^[A-Za-z0-9_]+$")
_NO_DATABASE = (
    "Could not reach the test database at {where}\n"
    "  {kind}: {error}\n\n"
    "These tests run on PostgreSQL: point the maintenance URL at a throwaway database whose role\n"
    "has CREATEDB (`python -m eifi1_server_kit.database.local_setup --app <app>` makes one)."
)


class ForeignDatabaseError(RuntimeError):
    """A test tried to open a database that is not a test database: refused before it opened."""


# --- names ---------------------------------------------------------------------------------


def worker_database_name(stem: str, worker_id: str, role: str = "", *, run_token: str = RUN_TOKEN) -> str:
    """One throwaway database's name, the one place that knows the rule :data:`WORKER_DATABASE`
    reads back: ``<stem>_<worker>[_<role>]_<run token>`` (``staunlabor_test_gw0_p4711``,
    ``…_gw0_migrations_p4711``). A database named any other way is one the sweep never drops."""
    name = "_".join(part for part in (stem, worker_id, role, run_token) if part)
    if not _NAME.match(name):
        raise ValueError(f"a test database's name is letters, digits and underscores: {name!r}")
    return name


def with_database(url: str, name: str) -> str:
    """``url`` naming the database ``name`` instead, its query (a socket's ``?host=``) kept."""
    return make_url(url).set(database=name).render_as_string(hide_password=False)


def owner_is_gone(pid: int) -> bool:
    """Is the process that built a database no longer running? Signal 0 asks without sending.
    The error is one-directional on purpose: a recycled pid leaves an orphan for a while, but a
    live worker's database is never dropped, because its own pid always answers."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a database error, through SQLAlchemy's wrapper and the driver's: the
    dialect's exception carries ``sqlstate`` (or psycopg's ``pgcode``), asyncpg's own is its
    ``__cause__``."""
    for candidate in (getattr(exc, "orig", None), exc, getattr(getattr(exc, "orig", None), "__cause__", None)):
        code = getattr(candidate, "sqlstate", None) or getattr(candidate, "pgcode", None)
        if isinstance(code, str):
            return code
    return None


# --- the statements ------------------------------------------------------------------------


async def _run(url: str, statements: Sequence[tuple[str, Mapping[str, object]]]) -> list[list[Any]]:
    """Each statement on one AUTOCOMMIT connection, in order; each one's rows' first column."""
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            results: list[list[Any]] = []
            for statement, parameters in statements:
                result = await connection.execute(text(statement), dict(parameters))
                results.append(list(result.scalars()) if result.returns_rows else [])
            return results
    finally:
        await engine.dispose()


def _quoted(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"a test database's name is letters, digits and underscores: {name!r}")
    return f'"{name}"'


async def maintenance(url: str, *statements: str) -> None:
    """CREATE or DROP DATABASE on the maintenance database ``url``: outside a transaction, under
    an advisory lock (:data:`DDL_LOCK`), one worker at a time. A lock rather than a retry: a
    handful of statements per run, and a retry would have to recognise the message."""
    lock = {"key": DDL_LOCK}
    await _run(
        url,
        [
            ("SELECT pg_advisory_lock(:key)", lock),
            *((statement, {}) for statement in statements),
            ("SELECT pg_advisory_unlock(:key)", lock),
        ],
    )


async def create_database(url: str, name: str) -> None:
    """``CREATE DATABASE "<name>"`` beside the maintenance database ``url``."""
    await maintenance(url, f"CREATE DATABASE {_quoted(name)}")


async def drop_database(url: str, name: str, *, attempts: int = 5, pause: float = 1.0) -> None:
    """The role's own sessions on ``name`` ended, then a plain ``DROP DATABASE IF EXISTS`` —
    never ``WITH (FORCE)`` (the module's docstring). A drop refused because the database is
    still in use (SQLSTATE 55006: a session just ended can linger a moment, an autovacuum worker
    is asked to stop and waited for) is tried again, ``attempts`` times ``pause`` seconds apart;
    the last refusal, and any other error, is raised."""
    quoted = _quoted(name)
    await _run(
        url,
        [
            (
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                " WHERE datname = :name AND usename = current_user AND pid <> pg_backend_pid()",
                {"name": name},
            )
        ],
    )
    if attempts < 1:
        raise ValueError("attempts counts tries: 1 or more")
    attempt = 1
    while True:
        try:
            await maintenance(url, f"DROP DATABASE IF EXISTS {quoted}")
            return
        except DBAPIError as exc:
            if attempt >= attempts or sqlstate(exc) != OBJECT_IN_USE:
                raise
        attempt += 1
        await asyncio.sleep(pause)


async def sweep_orphans(url: str, stem: str) -> list[str]:
    """Drop the worker databases of runs whose process is gone — names of this suite's shape
    (:data:`WORKER_DATABASE`, ``stem``) only, never a live worker's; the names dropped."""
    (names,) = await _run(url, [("SELECT datname FROM pg_database WHERE datname LIKE :like", {"like": f"{stem}\\_%"})])
    dropped: list[str] = []
    for name in names:
        match = WORKER_DATABASE.match(name)
        if match and match["stem"] == stem and owner_is_gone(int(match["pid"])):
            await drop_database(url, name)
            dropped.append(name)
    return dropped


async def build_schema(url: str, metadata: MetaData) -> None:
    """The models' schema in the database at ``url`` (``create_all``)."""
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
    finally:
        await engine.dispose()


async def empty_tables(url: str | AsyncEngine, metadata: MetaData, *, drop_stray_tables: bool = False) -> None:
    """Every table of ``metadata`` emptied, children first, and on PostgreSQL every sequence
    restarted, so the next test's ids start at 1 again. DELETE, not TRUNCATE: on tables of a few
    rows it is a fraction of the cost (Kurvenschmiede measured 39 ms against 2.5 s a test).

    ``url`` may be an engine (0.34): the emptying then runs on it and leaves it open —
    Kurvenschmiede's, on the engine the test goes on to use, so no connection of its own.

    ``drop_stray_tables=True`` (0.34, Kurvenschmiede's) first drops every table of the
    database's default schema that ``metadata`` does not declare: a table a test built itself
    (``alembic_version``, to prove the schema check reads it) is otherwise still there in the
    next test, which boots against it. Dropped, not emptied: an EMPTY ``alembic_version`` reads
    as "never migrated", which a refusing schema check refuses to boot on. Only in a test
    worker's database (:data:`WORKER_DATABASE`'s shape, any stem) on PostgreSQL — any other is
    refused with :class:`ForeignDatabaseError` before anything is opened, as the guard refuses
    to open the developer's: a database the models did not build may hold tables of its own.
    A table the suite builds on purpose belongs in ``metadata``. The sequences are restarted
    after the drops, so a stray table's own sequence goes with it.
    """
    target = url.url if isinstance(url, AsyncEngine) else make_url(url)
    if drop_stray_tables:
        _refuse_to_drop_tables_outside_a_worker(target)
    engine = url if isinstance(url, AsyncEngine) else create_async_engine(url)
    try:
        async with engine.begin() as connection:
            if drop_stray_tables:
                await connection.run_sync(_drop_stray_tables, metadata)
            for table in reversed(metadata.sorted_tables):
                await connection.execute(table.delete())
            if connection.dialect.name == "postgresql":  # pragma: no cover - PostgreSQL only, the opt-in run's
                await _restart_sequences(connection)
    finally:
        if engine is not url:
            await engine.dispose()


def _refuse_to_drop_tables_outside_a_worker(url: URL) -> None:
    if url.get_backend_name() == "postgresql" and not WORKER_DATABASE.match(url.database or ""):
        raise ForeignDatabaseError(
            f"empty_tables drops stray tables only in a test worker's database (<stem>_<worker>_p<pid>): "
            f"{url.database!r} is not one"
        )


def _drop_stray_tables(connection: Connection, metadata: MetaData) -> list[str]:
    """Drop the default schema's tables ``metadata`` does not declare; their names."""
    inspector = inspect(connection)
    schema = inspector.default_schema_name
    declared = {table.name for table in metadata.tables.values() if table.schema in (None, schema)}
    stray = [name for name in inspector.get_table_names() if name not in declared]
    # CASCADE: a view or another stray table may depend on it. SQLite has no such word.
    cascade = " CASCADE" if connection.dialect.name == "postgresql" else ""
    for name in stray:
        connection.exec_driver_sql(
            f"DROP TABLE IF EXISTS {connection.dialect.identifier_preparer.quote(name)}{cascade}"
        )
    return stray


async def _restart_sequences(connection: AsyncConnection) -> None:  # pragma: no cover - PostgreSQL only
    found = await connection.execute(text("SELECT sequencename FROM pg_sequences WHERE schemaname = current_schema()"))
    for sequence in found.scalars():
        await connection.exec_driver_sql(f'ALTER SEQUENCE "{sequence}" RESTART')


# --- the guard -----------------------------------------------------------------------------


def only_test_databases(
    *, maintenance_database: str | None, stem: str | None, allowed: Collection[str] = ()
) -> Callable[[str, str | None], bool]:
    """The guard's rule: any engine that is not PostgreSQL (an app's SQLite unit tests); on
    PostgreSQL the maintenance database, a database of ``stem``'s worker shape, and ``allowed``.
    Nothing else — the development database least of all."""
    permitted = set(allowed) | ({maintenance_database} if maintenance_database else set())

    def allow(dialect: str, database: str | None) -> bool:
        if dialect != "postgresql":
            return True
        if database in permitted:
            return True
        match = WORKER_DATABASE.match(database or "")
        return bool(match and stem and match["stem"] == stem)

    return allow


def refuse_foreign_databases(allow: Callable[[str, str | None], bool]) -> Callable[[], None]:
    """Refuse, before it opens, every connection of every engine to a database ``allow(dialect,
    database)`` refuses: :class:`ForeignDatabaseError`. The function answered removes the guard.

    On SQLAlchemy's ``do_connect``, for the ``Engine`` class, so an engine built anywhere — a
    job's own session, a test's, the app's from settings a test forgot to pin — is held to it,
    and nothing reaches the database first."""

    def check(dialect: Any, _record: Any, cargs: Sequence[Any], cparams: Mapping[str, Any]) -> None:
        database = cparams.get("database") or cparams.get("dbname") or (cargs[0] if cargs else None)
        if not allow(dialect.name, None if database is None else str(database)):
            raise ForeignDatabaseError(
                f"a test tried to open {database!r}, which is not a test database: use the postgres_database "
                "fixture, or name it in postgres_allowed_databases"
            )

    event.listen(Engine, "do_connect", check)
    return lambda: event.remove(Engine, "do_connect", check)


# --- models equal migrations ---------------------------------------------------------------


def schema_differences(connection: Connection, metadata: MetaData) -> list[Any]:
    """Everything Alembic's autogenerate would write to turn the database on ``connection`` into
    ``metadata`` — ``[]`` when the migrations built exactly the models. Types and server
    defaults are compared too: off by default in Alembic, and off they hid 25 columns'
    ``DEFAULT`` clauses in Kurvenschmiede. Synchronous, for ``run_sync``::

        async with engine.connect() as connection:
            assert await connection.run_sync(schema_differences, Base.metadata) == []
    """
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    context = MigrationContext.configure(connection, opts={"compare_type": True, "compare_server_default": True})
    return list(compare_metadata(context, metadata))


def migration_chain_problems(migrations: Path | str) -> list[str]:
    """What keeps the migrations from being one line of revisions, as sentences: more than one
    head (two schemas, and a deploy would have to pick one), and a merge or a branch point.
    ``[]`` for one line. ``migrations`` is the directory holding ``versions/``."""
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(migrations))
    problems: list[str] = []
    heads = script.get_heads()
    if len(heads) != 1:
        problems.append(f"the migrations have {len(heads)} heads: {', '.join(sorted(heads)) or '(none)'}")
    for revision in script.walk_revisions():
        if revision.is_merge_point:
            problems.append(f"{revision.revision} merges {', '.join(sorted(revision._all_down_revisions))}")
        if revision.is_branch_point:
            problems.append(f"{revision.revision} is where the line branches")
    return problems


def revisions_importing(migrations: Path | str, package: str) -> list[str]:
    """The revision files that import ``package`` — the app they have to outlive
    (Kurvenschmiede's): a revision applied to a database must never need editing again, and one
    that reads the app needs editing every time the app moves. ``env.py`` is no revision."""
    versions = Path(migrations) / "versions"
    return sorted(
        path.name
        for path in versions.glob("*.py")
        if any(
            line.startswith((f"import {package}", f"from {package}"))
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    )


# --- the fixtures --------------------------------------------------------------------------


def postgres_url_or_skip(url: str | None, *, required: bool | None = None) -> str:
    """``url``, or skip the test that needs it when it is unset — or fail it when ``required``
    (by default: ``EIFI1_REQUIRE_POSTGRES=1``), so the gate never reports a skipped database
    suite as green."""
    if url:
        return url
    must = os.environ.get(REQUIRE_VARIABLE) == "1" if required is None else required
    reason = f"no PostgreSQL to run on: set {URL_VARIABLE} or override postgres_maintenance_url"
    if must:
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def postgres_maintenance_url() -> str:
    """The maintenance database's URL — a throwaway database whose role has CREATEDB, never the
    development one. Override it for the app's own variable; by default
    :data:`URL_VARIABLE`, through :func:`postgres_url_or_skip`."""
    return postgres_url_or_skip(os.environ.get(URL_VARIABLE))


@pytest.fixture(scope="session")
def postgres_metadata() -> MetaData:
    """The app's models' ``MetaData`` (``Base.metadata``): override it in the app's conftest."""
    pytest.fail("override the postgres_metadata fixture: return the app's Base.metadata", pytrace=False)


@pytest.fixture(scope="session")
def postgres_stem(postgres_maintenance_url: str) -> str:
    """The stem of every database name: the maintenance database's own name."""
    return str(make_url(postgres_maintenance_url).database)


@pytest.fixture(scope="session")
def postgres_worker_id(request: pytest.FixtureRequest) -> str:
    """pytest-xdist's worker (``gw0``), or ``master`` without it."""
    workerinput = getattr(request.config, "workerinput", None)
    return str(workerinput["workerid"]) if isinstance(workerinput, dict) else "master"


@pytest.fixture(scope="session")
def postgres_allowed_databases() -> Collection[str]:
    """PostgreSQL databases besides the plugin's that tests may open (keksdose's integration
    database): none by default."""
    return ()


async def _prepare(maintenance_url: str, stem: str, name: str, url: str, metadata: MetaData) -> None:
    await sweep_orphans(maintenance_url, stem)
    await drop_database(maintenance_url, name)
    await create_database(maintenance_url, name)
    await build_schema(url, metadata)


@pytest.fixture(scope="session")
def postgres_worker_url(
    postgres_maintenance_url: str, postgres_metadata: MetaData, postgres_stem: str, postgres_worker_id: str
) -> Iterator[str]:
    """This worker's own database, the models' schema in it, dropped at the end — after the
    orphans of crashed runs are swept. Synchronous, its async work through :func:`asyncio.run`:
    an engine made in a session-scoped event loop could not be used from the tests' own."""
    name = worker_database_name(postgres_stem, postgres_worker_id)
    url = with_database(postgres_maintenance_url, name)
    try:
        asyncio.run(_prepare(postgres_maintenance_url, postgres_stem, name, url, postgres_metadata))
    except Exception as exc:
        where = make_url(postgres_maintenance_url).render_as_string(hide_password=True).split("@")[-1]
        pytest.fail(_NO_DATABASE.format(where=where, kind=type(exc).__name__, error=exc), pytrace=False)
    yield url
    asyncio.run(drop_database(postgres_maintenance_url, name))


@pytest.fixture(scope="session")
def _postgres_emptying(postgres_worker_url: str, postgres_metadata: MetaData) -> Iterator[Callable[[], None]]:
    """Empty this worker's database: on ONE engine and connection for the worker's whole run,
    kept on an event loop of the plugin's own (0.34).

    An engine per test — and a connection and an event loop per test — was most of the
    fixture's cost (Kurvenschmiede: 91 ms a test against 82 on the test's own engine). One per
    worker is safe because nothing else ever touches it: an asyncpg connection belongs to the
    loop it was opened on, so it lives on the plugin's ``asyncio.Runner``, which runs only
    between tests (a sync fixture, as ``asyncio.run`` did) while the tests run on loops of their
    own and open engines of their own. Its loop is never made the thread's current one
    (``loop_factory``), so it cannot be picked up by a test. One idle connection per worker the
    whole run, pinged before each use, so a connection the server dropped is replaced instead of
    failing a test; disposed before the database is dropped."""
    with asyncio.Runner(loop_factory=asyncio.new_event_loop) as runner:
        engine = create_async_engine(postgres_worker_url, pool_size=1, max_overflow=0, pool_pre_ping=True)
        try:
            yield lambda: runner.run(empty_tables(engine, postgres_metadata, drop_stray_tables=True))
        finally:
            runner.run(engine.dispose())


@pytest.fixture
def postgres_database(postgres_worker_url: str, _postgres_emptying: Callable[[], None]) -> str:
    """This worker's database for this test: every table emptied, every sequence restarted, and
    every table the models do not declare dropped (0.34) — a table a test built for itself."""
    _postgres_emptying()
    return postgres_worker_url


@pytest.fixture
def postgres_empty_database(
    postgres_maintenance_url: str, postgres_stem: str, postgres_worker_id: str
) -> Iterator[str]:
    """A database of this test's own with nothing in it — for ``alembic upgrade head`` and the
    comparison with the models — dropped after the test."""
    name = worker_database_name(postgres_stem, postgres_worker_id, "migrations")
    asyncio.run(drop_database(postgres_maintenance_url, name))
    asyncio.run(create_database(postgres_maintenance_url, name))
    try:
        yield with_database(postgres_maintenance_url, name)
    finally:
        asyncio.run(drop_database(postgres_maintenance_url, name))


@pytest.fixture(scope="session", autouse=True)
def _postgres_guard(request: pytest.FixtureRequest) -> Iterator[None]:
    """Hold every test to :func:`only_test_databases` while the plugin is loaded."""
    maintenance_url: str | None = None
    try:
        maintenance_url = request.getfixturevalue("postgres_maintenance_url")
    except pytest.skip.Exception, pytest.fail.Exception:
        maintenance_url = None  # no database configured: every PostgreSQL connection is refused
    allowed = request.getfixturevalue("postgres_allowed_databases")
    url = make_url(maintenance_url) if maintenance_url else None
    remove = refuse_foreign_databases(
        only_test_databases(
            maintenance_database=url.database if url else None,
            stem=request.getfixturevalue("postgres_stem") if url else None,
            allowed=allowed,
        )
    )
    yield
    remove()
