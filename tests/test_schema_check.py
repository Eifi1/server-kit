"""The schema-drift check at boot (``eifi1_server_kit.database.schema``; keksdose's
``schema_check.py`` and Kurvenschmiede's ``schema.py``, round A of the kit inventory A7).

A migrations directory of three revisions is written per test, and a SQLite database holds the
``alembic_version`` each case needs. Alembic is the kit's dev dependency, never its own.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from eifi1_server_kit.database import schema
from eifi1_server_kit.database.schema import (
    MAX_LISTED,
    MIGRATE_HINT,
    SchemaOutOfDateError,
    SchemaState,
    check_schema,
    describe_drift,
    read_schema_state,
    stamp_head,
)

REVISION = '''"""{revision}"""

revision = "{revision}"
down_revision = {down}
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
'''


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    """``alembic/versions`` with 0001 → 0002 → 0003."""
    root = tmp_path / "alembic"
    (root / "versions").mkdir(parents=True)
    down = "None"
    for revision in ("0001", "0002", "0003"):
        (root / "versions" / f"{revision}_step.py").write_text(REVISION.format(revision=revision, down=down))
        down = repr(revision)
    return root


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    yield engine
    await engine.dispose()


async def _stamp(engine: AsyncEngine, *revisions: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        for revision in revisions:
            await connection.execute(text("INSERT INTO alembic_version VALUES (:r)"), {"r": revision})


# --- the sentence ------------------------------------------------------------------------------


def test_current_says_nothing() -> None:
    assert describe_drift({"0003"}, {"0003"}) is None


def test_behind_names_what_is_pending_and_the_command() -> None:
    drift = describe_drift({"0003"}, {"0001"}, ["0002", "0003"], hint="npm run dev:migrate")
    assert drift == (
        "the database is at 0001 but this build expects 0003, 2 pending: 0002, 0003. "
        "Every column added since then fails at query time (UndefinedColumnError). Run: npm run dev:migrate"
    )


def test_a_long_list_of_pending_revisions_stays_one_line() -> None:
    pending = [f"{n:04d}" for n in range(2, 30)]
    drift = describe_drift({"0029"}, {"0001"}, pending)
    assert drift is not None
    assert f"… and {len(pending) - MAX_LISTED} more" in drift and "0013" not in drift
    assert drift.endswith(f"Run: {MIGRATE_HINT}")


def test_ahead_is_told_apart_because_the_advice_is_the_opposite() -> None:
    drift = describe_drift({"0003"}, {"0049"}, unknown={"0049"})
    assert drift is not None
    assert "0049, which is not in this build's migration graph (head: 0003)" in drift
    assert "Upgrading cannot help" in drift and MIGRATE_HINT not in drift


def test_ahead_names_the_app_s_downgrade_to_this_build_s_head() -> None:
    """Kurvenschmiede's ``alembic downgrade <head>`` (0.34): ``{head}`` is the revision only
    this checkout knows to step down to. Behind never names it, and without one the advice
    stays in words."""
    downgrade = "cd backend && uv run alembic downgrade {head}"
    drift = describe_drift({"0003"}, {"0049"}, unknown={"0049"}, downgrade_hint=downgrade)
    assert drift is not None
    assert drift.endswith(
        "step the database back down from that checkout. Run there: cd backend && uv run alembic downgrade 0003"
    )
    behind = describe_drift({"0003"}, {"0001"}, ["0002", "0003"], downgrade_hint=downgrade)
    assert behind is not None and "downgrade" not in behind
    unnamed = describe_drift({"0003"}, {"0049"}, unknown={"0049"})
    assert unnamed is not None and unnamed.endswith("from that checkout.") and "downgrade" not in unnamed


def test_never_migrated_says_so() -> None:
    assert describe_drift({"0003"}, set()) == (
        f"the schema has never been migrated: alembic_version is empty and the code expects 0003. Run: {MIGRATE_HINT}"
    )


# --- the state ---------------------------------------------------------------------------------


async def test_the_state_reads_the_database_and_the_graph(engine: AsyncEngine, migrations: Path) -> None:
    await _stamp(engine, "0001")
    state = await read_schema_state(engine, migrations)
    assert state == SchemaState(heads=frozenset({"0003"}), applied=frozenset({"0001"}), pending=("0002", "0003"))
    assert not state.current


async def test_not_knowing_is_no_state(engine: AsyncEngine, migrations: Path, tmp_path: Path) -> None:
    assert await read_schema_state(engine, migrations) is None  # no alembic_version: create_all's
    await _stamp(engine, "0003")
    assert await read_schema_state(engine, tmp_path / "no-migrations-here") is None


async def test_a_pending_walk_that_fails_lists_nothing(
    engine: AsyncEngine, migrations: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic.script import ScriptDirectory

    def broken(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("a graph alembic cannot walk")

    monkeypatch.setattr(ScriptDirectory, "iterate_revisions", broken)
    await _stamp(engine, "0001")
    state = await read_schema_state(engine, migrations)
    assert state is not None and state.pending == ()


# --- the check ---------------------------------------------------------------------------------


async def test_advisory_logs_one_error_and_never_raises(
    engine: AsyncEngine, migrations: Path, caplog: pytest.LogCaptureFixture
) -> None:
    await _stamp(engine, "0002")
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.database"):
        drift = await check_schema(engine, migrations, hint="cd backend && uv run alembic upgrade head")
    assert drift is not None and "0002 but this build expects 0003, 1 pending: 0003" in drift
    assert [r.getMessage() for r in caplog.records] == [f"Database schema is out of date: {drift}"]


async def test_refusing_raises_for_behind_and_for_ahead(engine: AsyncEngine, migrations: Path) -> None:
    await _stamp(engine, "0001")
    with pytest.raises(SchemaOutOfDateError, match="0001 but this build expects 0003"):
        await check_schema(engine, migrations, refuse=True)
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE alembic_version SET version_num = '0049'"))
    with pytest.raises(SchemaOutOfDateError, match="Upgrading cannot help"):
        await check_schema(engine, migrations, refuse=True)
    with pytest.raises(SchemaOutOfDateError, match=r"Run there: alembic downgrade 0003$"):
        await check_schema(engine, migrations, refuse=True, downgrade_hint="alembic downgrade {head}")


async def test_current_and_not_knowing_stay_quiet_either_way(
    engine: AsyncEngine, migrations: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert await check_schema(engine, migrations, refuse=True) is None  # no alembic_version
        await _stamp(engine, "0003")
        assert await check_schema(engine, migrations, refuse=True) is None
        assert await check_schema(engine, migrations) is None
    assert caplog.records == []


async def test_a_check_out_of_time_is_not_knowing(
    engine: AsyncEngine, migrations: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def slow(_engine: AsyncEngine, _migrations: Path | str) -> SchemaState:
        await asyncio.sleep(1)
        raise AssertionError("never reached")

    monkeypatch.setattr(schema, "read_schema_state", slow)
    own = logging.getLogger("demoapp")
    with caplog.at_level(logging.DEBUG):
        assert await check_schema(engine, migrations, timeout=0.01) is None
        assert await check_schema(engine, migrations, refuse=True, timeout=0.01, log=own) is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert [(r.name, r.getMessage()) for r in warnings] == [
        ("demoapp", "schema check skipped: it took longer than 0.01 s")
    ]


async def test_refusing_waits_as_long_as_it_takes_advisory_five_seconds(
    engine: AsyncEngine, migrations: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kurvenschmiede (0.34): a cold database that answers slowly is the very case a refusing
    check is for, and 5 s let such a boot go on and serve it stale."""
    seen: list[float | None] = []
    real = asyncio.wait_for

    async def spy(awaitable: object, timeout: float | None) -> object:
        seen.append(timeout)
        return await real(awaitable, timeout=timeout)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "wait_for", spy)
    await check_schema(engine, migrations, refuse=True)
    await check_schema(engine, migrations)
    await check_schema(engine, migrations, refuse=True, timeout=2.5)
    assert seen == [None, 5.0, 2.5]


async def test_no_database_to_reach_is_said_when_refusing_and_the_boot_goes_on(
    migrations: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Marcel's rule: the app works on without its database; Kurvenschmiede (0.34) wants to
    read that it did. The error's class only — its text may carry the URL."""
    nowhere = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'no-such-dir' / 'app.db'}")
    try:
        with caplog.at_level(logging.DEBUG, logger="eifi1_server_kit.database"):
            assert await check_schema(nowhere, migrations, refuse=True) is None
            assert await check_schema(nowhere, migrations) is None
    finally:
        await nowhere.dispose()
    said = [(r.levelno, r.getMessage()) for r in caplog.records if "unreachable" in r.getMessage()]
    assert said == [
        (logging.WARNING, "schema check skipped: the database is unreachable (OperationalError)"),
        (logging.DEBUG, "schema check skipped: the database is unreachable (OperationalError)"),
    ]
    assert "no-such-dir" not in caplog.text


async def test_a_broken_migration_tree_is_not_this_check_s_to_report(
    engine: AsyncEngine, migrations: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (migrations / "versions" / "0004_broken.py").write_text("this is not python\n")
    await _stamp(engine, "0001")
    with caplog.at_level(logging.WARNING):
        assert await check_schema(engine, migrations, refuse=True) is None
    assert caplog.records == []


# --- stamping ----------------------------------------------------------------------------------


async def test_stamp_head_records_the_head_on_a_database_create_all_built(
    engine: AsyncEngine, migrations: Path
) -> None:
    def build(connection: Connection) -> None:
        connection.execute(text("CREATE TABLE notes (id INTEGER PRIMARY KEY)"))
        stamp_head(connection, migrations)

    async with engine.begin() as connection:
        await connection.run_sync(build)
    state = await read_schema_state(engine, migrations)
    assert state is not None and state.current
