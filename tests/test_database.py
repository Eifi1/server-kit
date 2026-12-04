"""The app's database (``eifi1_server_kit.database``, round A of the kit inventory A2): the
settings mixin, the engine's pool, the unit of work, the job's one connection, and the request's
session as FastAPI dependencies — committed with the route, so a failing commit is the answer's
500 (Staunlabor's test, lifted).

On SQLite through aiosqlite, as the kit's other ``sql`` tests: a file per test, so a second
session sees what the first committed. The pool's arguments are read off an engine on a
PostgreSQL URL, which connects nothing until asked.

No ``from __future__ import annotations``: the routes below are read by FastAPI.
"""

import importlib
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import String, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from eifi1_server_kit.database import (
    Database,
    DatabaseSettings,
    DatabaseUnreachableError,
    background_session,
    create_database_engine,
    release_for_long_wait,
    unit_of_work,
)
from eifi1_server_kit.database.dependencies import (
    DATABASE_STATE,
    DbSession,
    RequestSession,
    commit_boundary,
    database_of,
    session_dependencies,
)

POSTGRES_URL = "postgresql+asyncpg://app:secret-password@db.example.com:5432/app"


class Base(DeclarativeBase):
    pass


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(String(100))


class AppSettings(BaseSettings, DatabaseSettings):
    model_config = SettingsConfigDict(env_prefix="DEMOAPP_")


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(
        DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'app.db'}"), hide_parameters=True
    )
    async with database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


async def _count(database: Database) -> int:
    async with database.sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(Note)) or 0)


# --- the settings ------------------------------------------------------------------------------


def test_the_settings_read_the_app_s_variables_and_default_to_the_shared_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMOAPP_DATABASE_URL", POSTGRES_URL)
    settings = AppSettings()
    assert (settings.db_pool_size, settings.db_max_overflow, settings.db_pool_timeout) == (1, 1, 10.0)
    assert "secret-password" not in repr(settings)

    monkeypatch.setenv("DEMOAPP_DB_POOL_SIZE", "2")
    monkeypatch.setenv("DEMOAPP_DB_MAX_OVERFLOW", "2")
    assert (AppSettings().db_pool_size, AppSettings().db_max_overflow) == (2, 2)  # keksdose's


def test_the_settings_name_no_database_of_their_own_and_bound_the_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEMOAPP_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="database_url"):
        AppSettings()
    with pytest.raises(ValidationError):
        DatabaseSettings(database_url=POSTGRES_URL, db_pool_size=0)
    with pytest.raises(ValidationError):
        DatabaseSettings(database_url=POSTGRES_URL, db_pool_timeout=0)


# --- the engine --------------------------------------------------------------------------------


async def test_a_server_database_gets_the_app_s_pool_and_a_job_exactly_one_connection() -> None:
    settings = DatabaseSettings(database_url=POSTGRES_URL, db_pool_size=2, db_max_overflow=3, db_pool_timeout=7)
    engine = create_database_engine(settings, hide_parameters=True)
    job = create_database_engine(settings, hide_parameters=False, job=True)
    try:
        pool = engine.sync_engine.pool
        assert (pool.size(), pool._max_overflow, pool._timeout) == (2, 3, 7)  # type: ignore[attr-defined]
        assert engine.sync_engine.hide_parameters is True
        job_pool = job.sync_engine.pool
        assert (job_pool.size(), job_pool._max_overflow, job_pool._timeout) == (1, 0, 7)  # type: ignore[attr-defined]
        assert job.sync_engine.hide_parameters is False
    finally:
        await engine.dispose()
        await job.dispose()


async def test_the_app_s_own_engine_options_go_on_after_the_kit_s() -> None:
    engine = create_database_engine(
        DatabaseSettings(database_url=POSTGRES_URL), hide_parameters=True, pool_pre_ping=True, pool_timeout=3
    )
    try:
        assert engine.sync_engine.pool._pre_ping is True
        assert engine.sync_engine.pool._timeout == 3  # type: ignore[attr-defined]
    finally:
        await engine.dispose()


async def test_sqlite_takes_no_pool_arguments(tmp_path: Path) -> None:
    engine = create_database_engine(
        DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'x.db'}"), hide_parameters=False
    )
    try:
        async with engine.connect():
            pass
    finally:
        await engine.dispose()


# --- the unit of work --------------------------------------------------------------------------


async def test_the_unit_of_work_commits_a_clean_end_and_rolls_back_a_raise(database: Database) -> None:
    async with database.unit_of_work() as session:
        session.add(Note(text="kept"))  # flushed by the commit, never by hand
    assert await _count(database) == 1

    with pytest.raises(RuntimeError, match="halfway"):
        async with database.unit_of_work() as session:
            session.add(Note(text="dropped"))
            await session.flush()
            raise RuntimeError("halfway")
    assert await _count(database) == 1


async def test_unit_of_work_wraps_a_session_that_is_already_open(database: Database) -> None:
    async with database.sessions() as session:
        async with unit_of_work(session):
            session.add(Note(text="one"))
        async with unit_of_work(session):
            session.add(Note(text="two"))
            await session.commit()  # a writer's own commit: the boundary has nothing left to do
    assert await _count(database) == 2


async def test_a_commit_that_fails_raises_out_of_the_block(database: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(_self: AsyncSession) -> None:
        raise RuntimeError("the database went away at the commit")

    monkeypatch.setattr(AsyncSession, "commit", refuse)
    with pytest.raises(RuntimeError, match="went away"):
        async with database.unit_of_work() as session:
            session.add(Note(text="lost"))
    monkeypatch.undo()
    assert await _count(database) == 0


# --- reachable ---------------------------------------------------------------------------------


async def test_a_reachable_database_says_nothing(database: Database) -> None:
    await database.ensure_reachable()


async def test_an_unreachable_one_says_where_without_the_password_and_what_to_do(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-directory" / "app.db"
    database = Database(DatabaseSettings(database_url=f"sqlite+aiosqlite:///{missing}"), hide_parameters=True)
    try:
        with pytest.raises(DatabaseUnreachableError) as refused:
            await database.ensure_reachable(hint="Run once: bash scripts/setup-postgres.sh")
    finally:
        await database.dispose()
    message = str(refused.value)
    assert str(missing) in message
    assert "OperationalError" in message
    assert "password authentication" in message
    assert message.endswith("Run once: bash scripts/setup-postgres.sh")

    plain = Database(DatabaseSettings(database_url=f"sqlite+aiosqlite:///{missing}"), hide_parameters=True)
    try:
        with pytest.raises(DatabaseUnreachableError) as refused:
            await plain.ensure_reachable()
    finally:
        await plain.dispose()
    assert str(refused.value).endswith("one-time setup has not been run.")


async def test_an_unreachable_server_is_named_without_its_password() -> None:
    database = Database(
        DatabaseSettings(database_url="postgresql+asyncpg://app:secret-password@127.0.0.1:1/app"), hide_parameters=True
    )
    try:
        with pytest.raises(DatabaseUnreachableError) as refused:
            await database.ensure_reachable()
    finally:
        await database.dispose()
    assert "127.0.0.1:1/app" in str(refused.value)
    assert "secret-password" not in str(refused.value)


# --- a job's session ---------------------------------------------------------------------------


async def test_a_background_session_has_its_own_engine_and_disposes_it(database: Database, tmp_path: Path) -> None:
    settings = DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    async with background_session(settings, hide_parameters=True) as session:
        engine = session.bind
        assert engine is not database.engine
        session.add(Note(text="a job's"))
        await session.commit()  # the job's own policy
    assert await _count(database) == 1


async def test_release_for_long_wait_commits_and_lets_a_job_s_connection_go(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    disposed: list[object] = []
    async with background_session(settings, hide_parameters=True) as session:
        session.add(Note(text="before the wait"))
        engine = session.bind
        assert isinstance(engine, AsyncEngine)
        original = AsyncEngine.dispose

        async def counting(self: object, close: bool = True) -> None:
            disposed.append(self)
            assert isinstance(self, AsyncEngine)
            await original(self, close)

        monkeypatch.setattr(AsyncEngine, "dispose", counting)
        await release_for_long_wait(session)
        assert disposed == [engine]
        session.add(Note(text="after the wait"))  # a fresh connection, a fresh transaction
        await session.commit()
    assert await _count(database) == 2


async def test_release_for_long_wait_only_commits_a_request_s_session(database: Database) -> None:
    async with database.sessions() as session:
        session.add(Note(text="written"))
        await release_for_long_wait(session)
        assert not session.in_transaction()
    assert await _count(database) == 1


async def test_a_background_session_on_the_app_s_own_engine_factory(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """keksdose's: the job's engine is the app's ``create_engine(job=True)`` (its PRAGMAs, its
    socket, its tests' guard), looked up when the job starts, and ``prepare`` arms the session
    (its RLS bypass) before the block runs. Disposed at the end and by a long wait, as ever."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'app.db'}"
    built: list[AsyncEngine] = []
    prepared: list[bool] = []

    def create_engine() -> AsyncEngine:
        built.append(create_database_engine(DatabaseSettings(database_url=url), hide_parameters=False, job=True))
        return built[-1]

    async def bypass(session: AsyncSession) -> None:
        prepared.append(session.in_transaction())
        session.info["bypass"] = True

    disposed: list[object] = []
    original = AsyncEngine.dispose

    async def counting(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)
        await original(self, close)

    monkeypatch.setattr(AsyncEngine, "dispose", counting)
    async with background_session(engine_factory=lambda: create_engine(), prepare=bypass) as session:
        assert session.bind is built[0] and session.info["bypass"] is True
        session.add(Note(text="a job's"))
        await release_for_long_wait(session)
        assert disposed == [built[0]]
        session.add(Note(text="after the wait"))
        await session.commit()
    assert prepared == [False] and disposed == [built[0], built[0]]
    assert await _count(database) == 2

    def guarded() -> AsyncEngine:
        raise RuntimeError("a test tried to open a database that is not a test database")

    with pytest.raises(RuntimeError, match="not a test database"):
        async with background_session(engine_factory=guarded):
            pass  # pragma: no cover - never entered
    assert len(disposed) == 2


async def test_a_background_session_takes_the_settings_or_an_engine_factory(tmp_path: Path) -> None:
    settings = DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")

    def factory() -> AsyncEngine:
        return create_database_engine(settings, hide_parameters=True, job=True)

    refused: list[Any] = [
        lambda: background_session(settings, hide_parameters=True, engine_factory=factory),
        lambda: background_session(engine_factory=factory, pool_pre_ping=True),  # type: ignore[call-overload]
        lambda: background_session(settings),  # type: ignore[call-overload]
    ]
    for call in refused:
        with pytest.raises(TypeError, match="engine_factory"):
            call()


# --- the request's session ---------------------------------------------------------------------


def _client(app: FastAPI) -> AsyncClient:
    # As a server answers: the 500 is sent, and the exception goes to its log.
    return AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test")


def _notes_app(database: Database) -> FastAPI:
    app = FastAPI()
    setattr(app.state, DATABASE_STATE, database)

    @app.post("/notes", status_code=201)
    async def add_note(text: str, session: RequestSession) -> dict[str, str]:
        session.add(Note(text=text))
        if text == "refused":
            raise HTTPException(409, "refused after the write")
        return {"text": text}

    return app


async def test_a_route_s_session_commits_when_it_returned_and_rolls_back_when_it_raised(database: Database) -> None:
    async with _client(_notes_app(database)) as client:
        assert (await client.post("/notes", params={"text": "kept"})).status_code == 201
        assert (await client.post("/notes", params={"text": "refused"})).status_code == 409
    assert await _count(database) == 1


async def test_a_commit_that_fails_is_the_answer_s_500_and_writes_nothing(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Staunlabor's: function-scoped, the commit ends with the route, before the answer."""

    async def refuse(_self: AsyncSession) -> None:
        raise RuntimeError("the database went away at the commit")

    async with _client(_notes_app(database)) as client:
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            response = await client.post("/notes", params={"text": "lost"})
    assert response.status_code == 500
    assert await _count(database) == 0


async def test_the_app_wide_boundary_commits_the_session_every_dependency_shares(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """keksdose's shape: the lifetime request-scoped, the commit function-scoped, app-wide."""
    app = FastAPI(dependencies=[Depends(commit_boundary, scope="function")])
    app.state.database = database

    async def author(session: DbSession) -> str:
        session.add(Note(text="by a dependency"))
        return "dependency"

    @app.post("/notes", status_code=201)
    async def add_note(by: Annotated[str, Depends(author)], session: DbSession) -> dict[str, int]:
        session.add(Note(text=f"by the route, beside the {by}'s"))
        return {"pending": len(session.new)}

    async def refuse(_self: AsyncSession) -> None:
        raise RuntimeError("the database went away at the commit")

    async with _client(app) as client:
        assert (await client.post("/notes")).json() == {"pending": 2}  # one session for both
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            assert (await client.post("/notes")).status_code == 500
    assert await _count(database) == 2


async def test_an_app_without_its_database_says_what_to_set() -> None:
    app = FastAPI()

    @app.get("/probe")
    async def probe(session: RequestSession) -> None:
        return None

    with pytest.raises(RuntimeError, match=r"app\.state\.database is not set"):
        database_of(Request({"type": "http", "app": app}))
    async with _client(app) as client:
        assert (await client.get("/probe")).status_code == 500


async def test_session_dependencies_read_the_app_s_own_factory_on_every_request(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """keksdose's: no ``app.state.database``; a module-level factory its ``client`` fixture
    rebinds per test while one app serves them all. The split (lifetime and boundary) and the
    route's own unit of work, each committing before the answer."""
    other = Database(
        DatabaseSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'other.db'}"), hide_parameters=True
    )
    async with other.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory: dict[str, async_sessionmaker[AsyncSession]] = {"now": database.sessions}
    deps = session_dependencies(lambda: factory["now"])
    app = FastAPI(dependencies=[Depends(deps.commit_boundary, scope="function")])

    async def author(session: Annotated[AsyncSession, Depends(deps.db_session)]) -> str:
        session.add(Note(text="by a dependency"))
        return "dependency"

    @app.post("/notes", status_code=201)
    async def add_note(
        by: Annotated[str, Depends(author)], session: Annotated[AsyncSession, Depends(deps.db_session)]
    ) -> dict[str, int]:
        session.add(Note(text=f"by the route, beside the {by}'s"))
        return {"pending": len(session.new)}

    @app.post("/own", status_code=201)
    async def own(text: str, session: Annotated[AsyncSession, deps.request_session]) -> None:
        session.add(Note(text=text))
        if text == "refused":
            raise HTTPException(409, "refused after the write")

    async def refuse(_self: AsyncSession) -> None:
        raise RuntimeError("the database went away at the commit")

    async with _client(app) as client:
        assert (await client.post("/notes")).json() == {"pending": 2}  # one session for both
        factory["now"] = other.sessions  # the next test's database, the same app
        assert (await client.post("/notes")).status_code == 201
        assert (await client.post("/own", params={"text": "kept"})).status_code == 201
        assert (await client.post("/own", params={"text": "refused"})).status_code == 409
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            assert (await client.post("/notes")).status_code == 500
    assert (await _count(database), await _count(other)) == (2, 3)
    await other.dispose()


# --- the extras --------------------------------------------------------------------------------


def test_the_package_names_its_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("eifi1_server_kit.database", "eifi1_server_kit.database.engine"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy.ext.asyncio", None)
    with pytest.raises(
        ImportError, match=r"database needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit\[sql\]"
    ):
        importlib.import_module("eifi1_server_kit.database")


def test_the_dependencies_name_their_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.database.dependencies", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.database.dependencies")


def test_the_dependencies_refuse_a_fastapi_without_dependency_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    import fastapi

    def old_depends(dependency: object = None, *, use_cache: bool = True) -> object:
        return dependency

    monkeypatch.delitem(sys.modules, "eifi1_server_kit.database.dependencies", raising=False)
    monkeypatch.setattr(fastapi, "Depends", old_depends)
    with pytest.raises(ImportError, match="Depends takes scope="):
        importlib.import_module("eifi1_server_kit.database.dependencies")
