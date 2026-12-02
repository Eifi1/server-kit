"""The PostgreSQL pytest plugin (``eifi1_server_kit.database.testing``, round A of the kit
inventory A11): names, the drop without ``WITH (FORCE)``, the orphan sweep, the guard against
the developer's database, and the models-equal-migrations checks.

Three kinds of test: the rules with a fake for the statements (always); the fixtures in a
session of their own through ``pytester``, on SQLite with the PostgreSQL statements faked
(always); and the statements themselves on a real PostgreSQL (with ``EIFI1_TEST_POSTGRES_URL``).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, insert, inspect, make_url, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from eifi1_server_kit.database import testing
from eifi1_server_kit.database.testing import (
    DDL_LOCK,
    OBJECT_IN_USE,
    REQUIRE_VARIABLE,
    RUN_TOKEN,
    WORKER_DATABASE,
    ForeignDatabaseError,
    build_schema,
    create_database,
    drop_database,
    empty_tables,
    migration_chain_problems,
    only_test_databases,
    owner_is_gone,
    postgres_url_or_skip,
    refuse_foreign_databases,
    revisions_importing,
    schema_differences,
    sqlstate,
    sweep_orphans,
    with_database,
    worker_database_name,
)

MAINTENANCE = "postgresql+asyncpg://kit:secret@127.0.0.1:5432/kit_test"


def _dead_pid() -> int:
    """A pid whose process has ended (a child, waited for)."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


# --- names ---------------------------------------------------------------------------------


def test_a_worker_database_is_named_so_the_sweep_reads_it_back() -> None:
    assert worker_database_name("kit_test", "gw3") == f"kit_test_gw3_{RUN_TOKEN}"
    assert worker_database_name("kit_test", "master", "migrations", run_token="p42") == "kit_test_master_migrations_p42"
    template = WORKER_DATABASE.match(worker_database_name("kit_test", "gw0", "migrations0034", run_token="p7"))
    assert template is not None and (template["stem"], template["pid"]) == ("kit_test", "7")
    assert WORKER_DATABASE.match("kit_test") is None
    with pytest.raises(ValueError, match="letters, digits and underscores"):
        worker_database_name('kit"; DROP', "gw0")


def test_with_database_keeps_the_rest_of_the_url() -> None:
    socket = "postgresql+asyncpg://kit:secret@/kit_test?host=/cloudsql/project:region:instance"
    moved = make_url(with_database(socket, "kit_test_gw0_p1"))
    assert (moved.database, moved.password, dict(moved.query)) == (
        "kit_test_gw0_p1",
        "secret",
        {"host": "/cloudsql/project:region:instance"},
    )


def test_a_live_process_is_never_taken_for_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    assert owner_is_gone(os.getpid()) is False
    assert owner_is_gone(_dead_pid()) is True

    def not_yours(_pid: int, _signal: int) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "kill", not_yours)
    assert owner_is_gone(1) is False  # somebody else's, alive


class _DriverError(Exception):
    def __init__(self, **attributes: object) -> None:
        super().__init__("refused")
        for name, value in attributes.items():
            setattr(self, name, value)


def _refusal(code: str | None, *, attribute: str = "sqlstate", behind: bool = False) -> DBAPIError:
    if behind:
        cause = _DriverError(**{attribute: code})
        orig = _DriverError()
        orig.__cause__ = cause
    else:
        orig = _DriverError(**({attribute: code} if code else {}))
    return DBAPIError("DROP DATABASE", {}, orig)


def test_the_sqlstate_is_read_through_the_driver_s_wrappers() -> None:
    assert sqlstate(_refusal(OBJECT_IN_USE)) == OBJECT_IN_USE
    assert sqlstate(_refusal("42501", attribute="pgcode")) == "42501"
    assert sqlstate(_refusal(OBJECT_IN_USE, behind=True)) == OBJECT_IN_USE  # asyncpg's, behind the dialect's
    assert sqlstate(_refusal(None)) is None


# --- the statements, faked -----------------------------------------------------------------


class FakeServer:
    """Records what the plugin sends, answers the listing, and refuses as told."""

    def __init__(self, databases: Sequence[str] = (), refusals: Sequence[BaseException] = ()) -> None:
        self.sent: list[str] = []
        self.databases = list(databases)
        self.refusals = list(refusals)

    async def run(self, url: str, statements: Sequence[tuple[str, Mapping[str, object]]]) -> list[list[Any]]:
        answers: list[list[Any]] = []
        for statement, _parameters in statements:
            if statement.startswith("DROP DATABASE") and self.refusals:
                raise self.refusals.pop(0)
            self.sent.append(statement)
            answers.append(list(self.databases) if statement.startswith("SELECT datname") else [])
        return answers


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(testing, "_run", fake.run)
    monkeypatch.setattr(asyncio, "sleep", _no_wait)
    return fake


async def _no_wait(_seconds: float) -> None:
    return None


async def test_a_drop_ends_only_the_role_s_own_sessions_then_drops_plainly(server: FakeServer) -> None:
    await drop_database(MAINTENANCE, "kit_test_gw0_p1")
    terminate, lock, drop, unlock = server.sent
    assert "pg_terminate_backend" in terminate and "usename = current_user" in terminate
    assert (lock, unlock) == ("SELECT pg_advisory_lock(:key)", "SELECT pg_advisory_unlock(:key)")
    assert drop == 'DROP DATABASE IF EXISTS "kit_test_gw0_p1"'
    assert "FORCE" not in " ".join(server.sent)
    assert DDL_LOCK == 7402119


async def test_a_drop_refused_as_in_use_is_tried_again(server: FakeServer) -> None:
    server.refusals = [_refusal(OBJECT_IN_USE, behind=True), _refusal(OBJECT_IN_USE)]
    await drop_database(MAINTENANCE, "kit_test_gw0_p1")
    assert server.sent.count('DROP DATABASE IF EXISTS "kit_test_gw0_p1"') == 1


async def test_the_last_refusal_and_any_other_error_are_raised(server: FakeServer) -> None:
    server.refusals = [_refusal(OBJECT_IN_USE)] * 3
    with pytest.raises(DBAPIError):
        await drop_database(MAINTENANCE, "kit_test_gw0_p1", attempts=3)
    server.refusals = [_refusal("42501")]
    with pytest.raises(DBAPIError):
        await drop_database(MAINTENANCE, "kit_test_gw0_p1")
    with pytest.raises(ValueError, match="1 or more"):
        await drop_database(MAINTENANCE, "kit_test_gw0_p1", attempts=0)


async def test_a_name_that_needs_quoting_is_refused_before_anything_is_sent(server: FakeServer) -> None:
    with pytest.raises(ValueError, match="letters, digits and underscores"):
        await create_database(MAINTENANCE, 'x"; DROP DATABASE prod; --')
    assert server.sent == []


async def test_the_sweep_drops_only_this_suite_s_orphans(server: FakeServer) -> None:
    gone = _dead_pid()
    server.databases = [
        f"kit_test_gw0_p{gone}",  # this suite's, its run gone: swept
        f"kit_test_master_migrations_p{gone}",  # a role's, gone: swept
        f"kit_test_gw0_p{os.getpid()}",  # a live run's: kept
        f"kit_test_other_gw0_p{gone}",  # another stem's: kept
        "kit_test_backup",  # no worker's shape: kept
    ]
    dropped = await sweep_orphans(MAINTENANCE, "kit_test")
    assert dropped == [f"kit_test_gw0_p{gone}", f"kit_test_master_migrations_p{gone}"]


# --- the statements on SQLite: building and emptying ---------------------------------------


NOTES = MetaData()
PEOPLE = Table("people", NOTES, Column("id", Integer, primary_key=True), Column("name", String(20)))
NOTE = Table(
    "notes",
    NOTES,
    Column("id", Integer, primary_key=True),
    Column("person_id", Integer, nullable=True),
    Column("text", String(20)),
)


async def test_a_schema_is_built_and_emptied_children_first(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}"
    await build_schema(url, NOTES)
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(PEOPLE).values(name="Ada"))
            await connection.execute(insert(NOTE).values(person_id=1, text="hi"))
        await empty_tables(url, NOTES)
        async with engine.connect() as connection:
            assert (await connection.execute(select(PEOPLE))).all() == []
            assert (await connection.execute(select(NOTE))).all() == []
    finally:
        await engine.dispose()


async def test_emptying_can_drop_the_tables_a_test_built_and_leaves_an_engine_it_was_given_open(
    tmp_path: Path,
) -> None:
    """Kurvenschmiede's (0.34): an ``alembic_version`` a test built is the stamp every later test
    in the worker boots against. Dropped only when asked; an engine handed in is the caller's."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}"
    await build_schema(url, NOTES)
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            await connection.execute(text('CREATE TABLE "a test\'s own" (n INTEGER)'))
            await connection.execute(insert(PEOPLE).values(name="Ada"))
        await empty_tables(engine, NOTES)
        assert await _table_names(engine) == ["a test's own", "alembic_version", "notes", "people"]

        await empty_tables(engine, NOTES, drop_stray_tables=True)
        assert await _table_names(engine) == ["notes", "people"]  # the engine still works
        async with engine.connect() as connection:
            assert (await connection.execute(select(PEOPLE))).all() == []
    finally:
        await engine.dispose()


async def _table_names(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as connection:
        return sorted(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))


async def test_stray_tables_are_dropped_only_in_a_test_worker_s_postgresql_database() -> None:
    """Refused before anything is opened (port 1 answers nothing): a database the models did not
    build may hold tables of its own — the developer's least of all."""
    developers = "postgresql+asyncpg://kit:secret@127.0.0.1:1/kurvenschmiede"
    with pytest.raises(ForeignDatabaseError, match="'kurvenschmiede' is not one"):
        await empty_tables(developers, NOTES, drop_stray_tables=True)
    engine = create_async_engine(developers)
    try:
        with pytest.raises(ForeignDatabaseError):
            await empty_tables(engine, NOTES, drop_stray_tables=True)
    finally:
        await engine.dispose()
    worker = make_url(with_database(developers, worker_database_name("kurvenschmiede_test", "gw0")))
    testing._refuse_to_drop_tables_outside_a_worker(worker)  # a worker's: no refusal


async def test_the_statements_run_one_after_another_on_one_connection(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'any.db'}"
    answers = await testing._run(
        url,
        [
            ("CREATE TABLE t (n INTEGER)", {}),
            ("INSERT INTO t VALUES (:n)", {"n": 7}),
            ("SELECT n FROM t", {}),
        ],
    )
    assert answers == [[], [], [7]]


# --- the guard -----------------------------------------------------------------------------


def test_the_rule_allows_the_maintenance_database_the_suite_s_and_the_app_s() -> None:
    allow = only_test_databases(maintenance_database="kit_test", stem="kit_test", allowed={"kit_integration"})
    assert [
        name
        for name in ("kit", "kit_test", "kit_test_gw0_p1", "kit_integration", "other_test_gw0_p1", None)
        if allow("postgresql", name)
    ] == ["kit_test", "kit_test_gw0_p1", "kit_integration"]
    assert allow("sqlite", "/home/someone/app.db")  # another engine passes


async def test_the_guard_refuses_before_the_connection_opens_and_can_be_removed(tmp_path: Path) -> None:
    refused = tmp_path / "refused.db"
    remove = refuse_foreign_databases(lambda dialect, database: not str(database).endswith("refused.db"))
    try:
        engine = create_async_engine(f"sqlite+aiosqlite:///{refused}")
        with pytest.raises(ForeignDatabaseError, match=r"refused\.db"):
            async with engine.connect():
                pass
        await engine.dispose()
        assert not refused.exists()  # nothing reached it
        other = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'allowed.db'}")
        async with other.connect():
            pass
        await other.dispose()
    finally:
        remove()
    engine = create_async_engine(f"sqlite+aiosqlite:///{refused}")
    async with engine.connect():
        pass
    await engine.dispose()


async def test_the_session_s_guard_refuses_the_developer_s_postgresql() -> None:
    """This session loads the plugin (``tests/conftest.py``): ``kit`` is no test database, and
    the guard says so before a connection to port 1 could even fail."""
    engine = create_async_engine("postgresql+asyncpg://kit:secret@127.0.0.1:1/kit")
    try:
        with pytest.raises(ForeignDatabaseError, match="'kit'"):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()


def test_without_a_maintenance_database_every_postgresql_database_is_refused() -> None:
    allow = only_test_databases(maintenance_database=None, stem=None)
    assert not allow("postgresql", "kit_test_gw0_p1")
    assert not allow("postgresql", None)
    assert allow("sqlite", "/tmp/x.db")


# --- models equal migrations ---------------------------------------------------------------

REVISION = '''"""{revision}"""
{imports}
revision = "{revision}"
down_revision = {down}
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
'''


def _migrations(tmp_path: Path, chain: Mapping[str, object], imports: Mapping[str, str] | None = None) -> Path:
    root = tmp_path / "alembic"
    (root / "versions").mkdir(parents=True)
    for revision, down in chain.items():
        source = REVISION.format(revision=revision, down=repr(down), imports=(imports or {}).get(revision, ""))
        (root / "versions" / f"{revision}_step.py").write_text(source)
    (root / "env.py").write_text("from demoapp.models import Base  # env.py is no revision\n")
    return root


def test_one_line_of_revisions_has_no_problem(tmp_path: Path) -> None:
    assert migration_chain_problems(_migrations(tmp_path, {"0001": None, "0002": "0001", "0003": "0002"})) == []


def test_two_heads_a_branch_and_a_merge_are_problems(tmp_path: Path) -> None:
    branched = _migrations(tmp_path / "a", {"0001": None, "0002": "0001", "0003": "0001"})
    assert migration_chain_problems(branched) == [
        "the migrations have 2 heads: 0002, 0003",
        "0001 is where the line branches",
    ]
    merged = _migrations(tmp_path / "b", {"0001": None, "0002": "0001", "0003": "0001", "0004": ("0002", "0003")})
    assert migration_chain_problems(merged) == ["0004 merges 0002, 0003", "0001 is where the line branches"]


def test_a_revision_that_imports_the_app_is_named(tmp_path: Path) -> None:
    root = _migrations(
        tmp_path,
        {"0001": None, "0002": "0001"},
        imports={"0002": "from demoapp.domain import setpoint\n", "0001": "import sqlalchemy as sa\n"},
    )
    assert revisions_importing(root, "demoapp") == ["0002_step.py"]


async def test_the_models_and_the_database_are_compared_with_types_and_defaults(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'migrated.db'}"
    await build_schema(url, NOTES)
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(schema_differences, NOTES) == []
        async with engine.begin() as connection:
            await connection.execute(text("ALTER TABLE notes ADD COLUMN stray TEXT DEFAULT 'x'"))
        async with engine.connect() as connection:
            differences = await connection.run_sync(schema_differences, NOTES)
    finally:
        await engine.dispose()
    assert [difference[0] for difference in differences] == ["remove_column"]


# --- without a database --------------------------------------------------------------------


def test_no_url_skips_or_fails_as_the_gate_says(monkeypatch: pytest.MonkeyPatch) -> None:
    assert postgres_url_or_skip(MAINTENANCE) == MAINTENANCE
    monkeypatch.delenv(REQUIRE_VARIABLE, raising=False)
    with pytest.raises(pytest.skip.Exception, match="no PostgreSQL to run on"):
        postgres_url_or_skip(None)
    with pytest.raises(pytest.fail.Exception):
        postgres_url_or_skip("", required=True)
    monkeypatch.setenv(REQUIRE_VARIABLE, "1")
    with pytest.raises(pytest.fail.Exception):
        postgres_url_or_skip(None)


# --- the fixtures, in a session of their own ----------------------------------------------

#: The inner sessions' settings: no ini of the kit's reaches them.
INNER_INI = "[pytest]\nasyncio_mode = auto\nasyncio_default_fixture_loop_scope = function\n"

INNER_CONFTEST = """
import pytest
from sqlalchemy import Column, Integer, MetaData, Table

from eifi1_server_kit.database import testing

pytest_plugins = ["eifi1_server_kit.database.testing"]

SENT = []
ENGINES = []
_create_async_engine = testing.create_async_engine


async def run(url, statements):
    SENT.extend(statement for statement, _ in statements)
    return [[] for _ in statements]


def counted(url, **options):
    ENGINES.append(url)
    return _create_async_engine(url, **options)


@pytest.fixture(scope="session", autouse=True)
def _recorded():
    # The PostgreSQL statements, recorded: the files are SQLite's. Undone at the end, so the
    # session around this one gets the real ones back. Every engine the plugin builds, counted.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(testing, "_run", run)
        patch.setattr(testing, "create_async_engine", counted)
        yield

METADATA = MetaData()
Table("things", METADATA, Column("id", Integer, primary_key=True))


@pytest.fixture(scope="session")
def postgres_maintenance_url(tmp_path_factory):
    return f"sqlite+aiosqlite:///{tmp_path_factory.getbasetemp()}/kit_test"


@pytest.fixture(scope="session")
def postgres_stem():
    return "kit_test"  # a SQLite URL's database is a path


@pytest.fixture(scope="session")
def postgres_metadata():
    return METADATA
"""

INNER_TESTS = """
import os
import sqlite3

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from conftest import ENGINES, SENT


def _rows(url, add=False):
    connection = sqlite3.connect(url.split(":///", 1)[1])  # the file, without SQLAlchemy
    try:
        if add:
            connection.execute("INSERT INTO things DEFAULT VALUES")
            connection.commit()
        return connection.execute("SELECT count(*) FROM things").fetchone()[0]
    finally:
        connection.close()


def test_the_worker_database_is_built_once(postgres_worker_url, postgres_worker_id, postgres_stem):
    assert (postgres_worker_id, postgres_stem) == ("master", "kit_test")
    assert postgres_worker_url.endswith(f"kit_test_master_p{os.getpid()}")
    assert any(s.startswith("CREATE DATABASE") for s in SENT)
    assert _rows(postgres_worker_url, add=True) == 1


def test_each_test_starts_with_empty_tables(postgres_database):
    assert _rows(postgres_database) == 0


def test_a_migration_test_gets_a_database_of_its_own(postgres_empty_database):
    assert "kit_test_master_migrations_p" in postgres_empty_database


def test_the_allowed_databases_are_none_by_default(postgres_allowed_databases):
    assert tuple(postgres_allowed_databases) == ()


def _tables(url):
    connection = sqlite3.connect(url.split(":///", 1)[1])
    try:
        return sorted(row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    finally:
        connection.close()


def test_a_test_builds_a_table_of_its_own(postgres_database):
    connection = sqlite3.connect(postgres_database.split(":///", 1)[1])
    connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    connection.execute("INSERT INTO alembic_version VALUES ('0049')")
    connection.commit()
    connection.close()


def test_the_next_test_never_boots_against_it(postgres_database):
    assert _tables(postgres_database) == ["things"]


async def test_an_async_test_runs_on_a_loop_and_an_engine_of_its_own(postgres_database):
    engine = create_async_engine(postgres_database)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("INSERT INTO things DEFAULT VALUES"))
    finally:
        await engine.dispose()


def test_every_test_is_emptied_on_the_worker_s_one_engine(postgres_database):
    assert _rows(postgres_database) == 0
    assert ENGINES.count(postgres_database) == 2  # build_schema's, and the emptying's for every test
"""


def test_the_fixtures_build_empty_and_drop_the_worker_s_databases(pytester: pytest.Pytester) -> None:
    pytester.makeini(INNER_INI)
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(test_inner=INNER_TESTS)
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")
    result.assert_outcomes(passed=8)


def test_a_session_without_its_models_fails_and_one_without_a_database_skips(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EIFI1_TEST_POSTGRES_URL", raising=False)
    monkeypatch.delenv(REQUIRE_VARIABLE, raising=False)
    pytester.makeini(INNER_INI)
    pytester.makeconftest('pytest_plugins = ["eifi1_server_kit.database.testing"]\n')
    pytester.makepyfile(
        test_inner="""
def test_needs_the_models(postgres_metadata):
    pass

def test_needs_a_database(postgres_worker_url):
    pass

def test_needs_nothing():
    pass
"""
    )
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider", "-rs")
    result.assert_outcomes(passed=1, skipped=1, errors=1)


def test_a_database_that_cannot_be_built_fails_with_what_to_do(pytester: pytest.Pytester) -> None:
    pytester.makeini(INNER_INI)
    pytester.makeconftest(
        """
import pytest
from sqlalchemy import MetaData

from eifi1_server_kit.database import testing

pytest_plugins = ["eifi1_server_kit.database.testing"]


async def refuse(url, statements):
    raise OSError("connection refused")


@pytest.fixture(scope="session", autouse=True)
def _refused():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(testing, "_run", refuse)
        yield


@pytest.fixture(scope="session")
def postgres_maintenance_url():
    return "postgresql+asyncpg://kit:secret@127.0.0.1:1/kit_test"


@pytest.fixture(scope="session")
def postgres_metadata():
    return MetaData()
"""
    )
    pytester.makepyfile(test_inner="def test_needs_a_database(postgres_worker_url):\n    pass\n")
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*Could not reach the test database at 127.0.0.1:1/kit_test*", "*OSError*"])
    assert "secret" not in result.stdout.str()


# --- on a real PostgreSQL (EIFI1_TEST_POSTGRES_URL) ---------------------------------------


@pytest.fixture
async def scratch(postgres_maintenance_url: str, postgres_stem: str) -> AsyncIterator[str]:
    name = worker_database_name(postgres_stem, "gw99", "scratch")
    await drop_database(postgres_maintenance_url, name)
    await create_database(postgres_maintenance_url, name)
    yield name
    await drop_database(postgres_maintenance_url, name)


async def test_a_database_the_role_is_still_connected_to_is_dropped(
    postgres_maintenance_url: str, scratch: str
) -> None:
    """The role's own leftover session — a crashed run's — is ended, then the plain DROP."""
    lingering = create_async_engine(with_database(postgres_maintenance_url, scratch))
    connection = await lingering.connect()
    try:
        await drop_database(postgres_maintenance_url, scratch)
        (names,) = await testing._run(
            postgres_maintenance_url, [("SELECT datname FROM pg_database WHERE datname = :n", {"n": scratch})]
        )
        assert names == []
    finally:
        await connection.invalidate()  # its session was ended under it
        await lingering.dispose()


async def test_a_crashed_run_s_database_is_swept_and_a_live_one_kept(
    postgres_maintenance_url: str, postgres_stem: str
) -> None:
    orphan = worker_database_name(postgres_stem, "gw98", run_token=f"p{_dead_pid()}")
    live = worker_database_name(postgres_stem, "gw97")
    for name in (orphan, live):
        await create_database(postgres_maintenance_url, name)
    try:
        dropped = await sweep_orphans(postgres_maintenance_url, postgres_stem)
        assert orphan in dropped and live not in dropped
    finally:
        for name in (orphan, live):
            await drop_database(postgres_maintenance_url, name)


async def test_emptying_restarts_every_sequence(postgres_maintenance_url: str, scratch: str) -> None:
    url = with_database(postgres_maintenance_url, scratch)
    await build_schema(url, NOTES)
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(PEOPLE).values(name="Ada"))
            await connection.execute(insert(PEOPLE).values(name="Bo"))
        await empty_tables(url, NOTES)
        async with engine.begin() as connection:
            first = await connection.execute(insert(PEOPLE).values(name="Cy").returning(PEOPLE.c.id))
            assert first.scalar_one() == 1
    finally:
        await engine.dispose()


async def test_emptying_drops_a_test_s_tables_then_restarts_the_sequences_left(
    postgres_maintenance_url: str, scratch: str
) -> None:
    """The stray tables' drop on PostgreSQL (0.34): CASCADE takes a view on one along, a stray
    table's own sequence goes with it before the restart, and the models' tables stay."""
    url = with_database(postgres_maintenance_url, scratch)
    await build_schema(url, NOTES)
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32) NOT NULL)"))
            await connection.execute(text("CREATE TABLE own (id serial PRIMARY KEY, person_id int REFERENCES people)"))
            await connection.execute(text("CREATE VIEW own_view AS SELECT id FROM own"))
            await connection.execute(insert(PEOPLE).values(name="Ada"))
        await empty_tables(engine, NOTES, drop_stray_tables=True)
        (tables,) = await testing._run(url, [("SELECT tablename FROM pg_tables WHERE schemaname = 'public'", {})])
        assert sorted(tables) == ["notes", "people"]
        async with engine.begin() as connection:
            first = await connection.execute(insert(PEOPLE).values(name="Bo").returning(PEOPLE.c.id))
            assert first.scalar_one() == 1
    finally:
        await engine.dispose()
