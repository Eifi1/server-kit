"""The app's database: its settings, the engine, the sessions and the unit of work.

Staunlabor ``staunlabor/database.py`` (``Database``: the engine and its sessions, one per app,
on ``app.state.database``), keksdose ``infrastructure/database.py`` (``background_session``,
``release_for_long_wait``, the job engine's one connection, ``hide_parameters``) and
Kurvenschmiede ``infrastructure/database.py`` (``ensure_reachable``) — the same engine three
times, each with one of these halves. kastlan's ``create_engine`` is the engine alone.

**The pool is small, and the same in every app** (Marcel's "Obergrenzen in allen Apps",
2026-11-13): the apps share one Cloud SQL instance, and a full instance refuses every NEW
connection at once, so one app's burst would fail another's start. :class:`DatabaseSettings`
defaults to Staunlabor's and Kurvenschmiede's production cap, one connection and one more,
waiting ten seconds for one; keksdose's two and two is its own setting.

**A failed statement's parameters stay out of a deployment's log**: SQLAlchemy prints
``[parameters: (...)]`` — the row being written, an address, a name — in every error by
default. ``hide_parameters`` is required, so the app says which it is (keksdose's legal audit,
2026-11-11): ``True`` on a deployment, ``False`` on a laptop, where the values are the
developer's own clue.

What it does not do: create a schema (that is Alembic's), or commit for anybody who did not
ask — :meth:`Database.unit_of_work` and :func:`unit_of_work` are the one place a commit
happens, and the kit's stores flush and never commit.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial
from typing import Any, overload

from pydantic import BaseModel, ConfigDict, Field

try:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.database needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

__all__ = [
    "Database",
    "DatabaseSettings",
    "DatabaseUnreachableError",
    "background_session",
    "create_database_engine",
    "release_for_long_wait",
    "unit_of_work",
]

#: Where a :func:`background_session` keeps the short-lived engine it owns, on its session's
#: ``info``, so :func:`release_for_long_wait` can give its one connection back too.
_JOB_ENGINE = "eifi1_server_kit.database.job_engine"


class DatabaseSettings(BaseModel):
    """The database's settings, for the app's settings to INHERIT, so each reads its own
    variables (``STAUNLABOR_DATABASE_URL``, ``KURVENSCHMIEDE_DB_POOL_SIZE``)::

        class Settings(BaseSettings, DatabaseSettings, JobsSettings):
            model_config = SettingsConfigDict(env_prefix="STAUNLABOR_")
            database_url: str = Field(default=DEV_DATABASE_URL, repr=False)  # the app's own default
    """

    model_config = ConfigDict(from_attributes=True)

    #: The driver's URL (``postgresql+asyncpg://…``). On Cloud Run the app role's, from Secret
    #: Manager, with the Cloud SQL socket in it (``…@/app?host=/cloudsql/…``). No default: an
    #: app names its own development database, and a deployment that forgot the variable
    #: refuses to start instead of finding a database somewhere else. Never in a ``repr``.
    database_url: str = Field(repr=False)
    #: How many connections one process keeps open: one, on an instance four apps share.
    db_pool_size: int = Field(default=1, ge=1, le=20)
    #: How many more it opens under load and closes again after: one, never a third, because
    #: a full instance refuses a new connection at once, the other apps' included.
    db_max_overflow: int = Field(default=1, ge=0, le=20)
    #: How long a request waits for a free connection, in seconds: ten, not SQLAlchemy's
    #: thirty, so a full pool fails while the caller still waits for the answer.
    db_pool_timeout: float = Field(default=10.0, gt=0, le=120)


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def create_database_engine(
    settings: DatabaseSettings, *, hide_parameters: bool, job: bool = False, **engine_options: Any
) -> AsyncEngine:
    """An engine on ``settings.database_url`` with the app's pool::

        engine = create_database_engine(settings, hide_parameters=deployed)

    * **The pool** is ``db_pool_size`` + ``db_max_overflow``, waiting ``db_pool_timeout``
      seconds; a ``job`` engine — one background job's, disposed when it ends — takes exactly
      one connection whatever the settings say (keksdose's ``pool_args(job=True)``). SQLite's
      pools take none of these, so a ``sqlite`` URL gets none.
    * **``hide_parameters``** keeps a failed statement's values out of its error, so out of a
      deployment's log; required, so the app says which it is.
    * ``engine_options`` go to SQLAlchemy as they are, after the kit's (kastlan's
      ``pool_pre_ping`` and ``pool_recycle``, a ``connect_args``).
    """
    options: dict[str, Any] = {"hide_parameters": hide_parameters}
    if not _is_sqlite(settings.database_url):
        options |= {
            "pool_size": 1 if job else settings.db_pool_size,
            "max_overflow": 0 if job else settings.db_max_overflow,
            "pool_timeout": settings.db_pool_timeout,
        }
    return create_async_engine(settings.database_url, **(options | engine_options))


class DatabaseUnreachableError(RuntimeError):
    """There is no database at the configured URL; the message says where, what the driver
    said, and what to do (:meth:`Database.ensure_reachable`)."""


@asynccontextmanager
async def unit_of_work(session: AsyncSession) -> AsyncGenerator[AsyncSession]:
    """Commit ``session`` when the block ends cleanly, roll it back when it raises::

        async with database.sessions() as session, unit_of_work(session):
            await erase_one(session, user_id)

    The structural guard against silent data loss: a writer that flushes but forgets to commit
    still persists, and a failure halfway never leaves a half-written transaction. A writer may
    still commit inside the block (before handing work to a task that reads on its own
    session); the commit here then has nothing left to do. A commit that fails raises out of
    the block, as the failure it is. Work owed after the commit
    (:func:`~eifi1_server_kit.database.owe`) goes out from that commit; a rollback drops it.
    """
    try:
        yield session
    except Exception:
        await session.rollback()
        raise
    else:
        await session.commit()


class Database:
    """The engine and its session factory, one per app — built in ``create_app``, kept on
    ``app.state.database``, disposed when the app stops (Staunlabor's)::

        app.state.database = Database(settings, hide_parameters=is_deployed(settings.app_base_url))

    (``is_deployed`` is :func:`eifi1_server_kit.settings.is_deployed`.) Building it connects
    nothing: the first connection opens when a route first asks for a
    session, so routes that never ask answer with no database at all, or with one that is
    down. Sessions are not expired on commit: a route's answer reads the rows it wrote, and
    the commit comes before the answer is sent (:data:`~eifi1_server_kit.database.dependencies.request_session`).
    """

    def __init__(self, settings: DatabaseSettings, *, hide_parameters: bool, **engine_options: Any) -> None:
        self.engine = create_database_engine(settings, hide_parameters=hide_parameters, **engine_options)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncGenerator[AsyncSession]:
        """A session of its own, committed when the block ends cleanly and rolled back when it
        raises (:func:`unit_of_work`), closed either way — the request's, and a job's that
        commits once::

            async with database.unit_of_work() as session:
                await prune_account_rows(before=cutoff, sessions=SqlSessionStore(session, UserSession), …)
        """
        async with self.sessions() as session, unit_of_work(session):
            yield session

    async def ensure_reachable(self, *, hint: str = "") -> None:
        """Open one connection, and turn a failure into the sentence that fixes it
        (Kurvenschmiede's): for a command — the migrations, the seed, a feedback CLI — before
        it does any work, because the driver's own answer is twenty frames of asyncpg::

            await database.ensure_reachable(hint="Run once: npm run db:setup")

        :class:`DatabaseUnreachableError` names the database without its password, quotes what
        the driver said, and says what PostgreSQL does not: it answers a role that does not
        EXIST with the same "password authentication failed" as a wrong password, so the
        one-time setup not having run is the first thing to rule out. ``hint`` follows: the
        app's own commands. Broad on purpose: asyncpg raises its own types straight out of
        connect, none of them SQLAlchemy's.
        """
        try:
            async with self.engine.connect():
                pass
        except Exception as exc:
            where = self.engine.url.render_as_string(hide_password=True).split("@")[-1]
            message = (
                f"Cannot reach the database at {where}\n"
                f"  {type(exc).__name__}: {exc}\n\n"
                "PostgreSQL answers a role that does not EXIST with the same 'password authentication\n"
                "failed' it gives a wrong password, so the first thing to rule out is that the\n"
                "one-time setup has not been run."
            )
            raise DatabaseUnreachableError(f"{message}\n{hint}" if hint else message) from exc

    async def dispose(self) -> None:
        """Close the pool's connections: in the app's lifespan, after the last request."""
        await self.engine.dispose()


@overload  # pragma: no cover - a signature for the type checker
def background_session(
    settings: DatabaseSettings,
    *,
    hide_parameters: bool,
    prepare: Callable[[AsyncSession], Awaitable[object]] | None = None,
    **engine_options: Any,
) -> AbstractAsyncContextManager[AsyncSession]: ...
@overload  # pragma: no cover - a signature for the type checker
def background_session(
    *,
    engine_factory: Callable[[], AsyncEngine],
    prepare: Callable[[AsyncSession], Awaitable[object]] | None = None,
) -> AbstractAsyncContextManager[AsyncSession]: ...
def background_session(
    settings: DatabaseSettings | None = None,
    *,
    hide_parameters: bool | None = None,
    engine_factory: Callable[[], AsyncEngine] | None = None,
    prepare: Callable[[AsyncSession], Awaitable[object]] | None = None,
    **engine_options: Any,
) -> AbstractAsyncContextManager[AsyncSession]:
    """A session for a background job outside a request, on a SHORT-LIVED engine of its own
    with exactly one connection, disposed when the block ends (keksdose's)::

        async with background_session(settings, hide_parameters=deployed) as session:
            for row in await due_rows(session):
                ...
                await session.commit()  # per item: the job's own policy

    Never the app's long-lived engine: a job started from a scheduler or a request's
    background task holds its own connection for as long as it runs, outside the app's pool,
    and gives it back when it ends. Lifecycle only — the commit, rollback and failure policy is
    the job's (some commit per item, some never, some swallow a failing item); wrap the block
    in :func:`unit_of_work` for one commit at the end. :func:`release_for_long_wait` lets the
    one connection go during a long wait.

    **The app's own engine** (0.35, keksdose's): ``engine_factory`` in place of the settings
    builds the job's engine the way the app builds every engine — its SQLite PRAGMAs, its Cloud
    SQL socket, its own ``hide_parameters`` rule, and the guard its tests put on that one
    function (read when the job starts, so a test's patch holds). The block still disposes it,
    and :func:`release_for_long_wait` still lets its connection go::

        background_session(engine_factory=lambda: create_engine(job=True), prepare=enable_bypass_rls)

    ``prepare`` runs on the new session before the block does (keksdose's cross-tenant
    ``enable_bypass_rls``, which re-arms itself on every later transaction).
    """
    if engine_factory is not None:
        if settings is not None or hide_parameters is not None or engine_options:
            raise TypeError("background_session takes an engine_factory or the settings, not both")
        return _job_session(engine_factory, prepare)
    if settings is None or hide_parameters is None:
        raise TypeError("background_session takes the settings and hide_parameters, or an engine_factory")
    return _job_session(
        partial(create_database_engine, settings, hide_parameters=hide_parameters, job=True, **engine_options), prepare
    )


@asynccontextmanager
async def _job_session(
    engine_factory: Callable[[], AsyncEngine], prepare: Callable[[AsyncSession], Awaitable[object]] | None
) -> AsyncGenerator[AsyncSession]:
    engine = engine_factory()
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            session.info[_JOB_ENGINE] = engine
            if prepare is not None:
                await prepare(session)
            yield session
    finally:
        await engine.dispose()


async def release_for_long_wait(session: AsyncSession) -> None:
    """End the session's transaction and give its connection back before a long wait that
    needs no database — a model call, an upstream with a timeout of seconds (keksdose's)::

        rows = await read_what_the_scan_needs(session)
        await release_for_long_wait(session)  # COMMITS
        answer = await model.scan(rows)       # up to a minute, holding nothing
        session.add(Scan(...))                # a fresh connection, a fresh transaction

    **It commits**, so the caller must have nothing to roll back. Without it the reads before
    the call begin a transaction that then sits idle for the whole call, holding its snapshot
    and the locks a deploy's ``ALTER TABLE`` queues behind, on an instance the apps share. A
    request's session gives its connection back to the app's pool on that commit; a
    :func:`background_session` keeps its one connection in its one-slot pool until disposed,
    so its engine's pool is disposed too, and the next statement opens a fresh connection.
    Sessions are not expired on commit, so the rows read stay readable.
    """
    await session.commit()
    engine = session.info.get(_JOB_ENGINE)
    if isinstance(engine, AsyncEngine):
        await engine.dispose()
