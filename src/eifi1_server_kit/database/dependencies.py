"""The request's session as FastAPI dependencies: committed with the route, before the answer.

The unit of work of every app (Staunlabor ``staunlabor/database.py`` ``request_session``,
keksdose ``infrastructure/dependencies.py`` ``commit_boundary``, Kurvenschmiede
``infrastructure/database.py`` ``get_db_session``): one session per request, committed when
the route returned and rolled back when it raised. **It must be FUNCTION-scoped**, and that is
the point of shipping it: a ``yield`` dependency's default scope (``"request"``) ends AFTER the
response has been sent, so a commit that fails there comes too late — the client was already
told 201 for a row that is not there, and Starlette answers "Caught handled exception, but
response already started" instead of the app's handler (keksdose met it; Kurvenschmiede's
``get_db_session`` still commits there). Function-scoped, the commit ends with the route, and
its failure is the answer's 500.

Two ways to use it, one per app:

* :data:`RequestSession` (Staunlabor's): the routes that need the database ask for the
  session, and it commits with them. A dependency that depends on it is function-scoped too.
* :func:`db_session` and :func:`commit_boundary` (keksdose's): the session's LIFETIME as an
  ordinary request-scoped dependency, which the app's other dependencies may share, and the
  boundary on its own, function-scoped, for the whole app —
  ``FastAPI(dependencies=[Depends(commit_boundary, scope="function")])``. Every route then
  commits the session it used, and one that used none opens one that never connects.

Both read the app's :class:`~eifi1_server_kit.database.Database` from ``app.state.database``.
An app whose session factory lives elsewhere — keksdose's, module-level, built on first use and
rebound by its tests per test — builds the same dependencies over its own factory with
:func:`session_dependencies` (0.35). The ``fastapi`` extra, and a FastAPI whose ``Depends`` takes
``scope=`` (every app's does).

No ``from __future__ import annotations``: FastAPI reads these signatures.
"""

import inspect
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any, cast

try:
    from fastapi import Depends, Request
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.database.dependencies needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc
if "scope" not in inspect.signature(Depends).parameters:
    raise ImportError(
        "eifi1_server_kit.database.dependencies needs a FastAPI whose Depends takes scope=: the unit of work "
        "must end with the route, before the answer is sent."
    )
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eifi1_server_kit.database.engine import Database, unit_of_work

__all__ = [
    "DATABASE_STATE",
    "DbSession",
    "RequestSession",
    "SessionDependencies",
    "commit_boundary",
    "database_of",
    "db_session",
    "request_session",
    "request_unit_of_work",
    "session_dependencies",
]

#: Where the app keeps its :class:`~eifi1_server_kit.database.Database`: ``app.state.database``.
DATABASE_STATE = "database"


def database_of(request: Request) -> Database:
    """The app's :class:`~eifi1_server_kit.database.Database`, from ``app.state.database``; a
    ``RuntimeError`` naming what to set when the app never set it."""
    database = getattr(request.app.state, DATABASE_STATE, None)
    if database is None:
        raise RuntimeError(f"app.state.{DATABASE_STATE} is not set: build the app's Database in create_app")
    return cast("Database", database)


async def request_unit_of_work(request: Request) -> AsyncIterator[AsyncSession]:
    """The request's session, committed when the route returned and rolled back when it raised:
    the dependency behind :data:`request_session`. Function-scoped only through it."""
    async with database_of(request).unit_of_work() as session:
        yield session


#: The request's session, committed with the route (``scope="function"``)::
#:
#:     @router.post("/notes", status_code=201)
#:     async def add_note(body: NoteIn, session: RequestSession) -> NoteOut: ...
request_session = Depends(request_unit_of_work, scope="function")

#: The parameter type of a route or a dependency that works on the request's session.
RequestSession = Annotated[AsyncSession, request_session]


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """The request's session, its LIFETIME only: opened on first use, closed after the answer,
    which discards anything uncommitted. The commit is :func:`commit_boundary`'s, app-wide."""
    async with database_of(request).sessions() as session:
        yield session


#: The parameter type of a route or a dependency on :func:`db_session`'s session.
DbSession = Annotated[AsyncSession, Depends(db_session)]


async def commit_boundary(session: DbSession) -> AsyncIterator[None]:
    """Commit the request's :func:`db_session` when the route returned, roll it back when it
    raised — registered once for the whole app, function-scoped::

        app = FastAPI(dependencies=[Depends(commit_boundary, scope="function")])

    A function-scoped dependency may depend on a request-scoped one (the reverse is what
    FastAPI forbids), so every dependency of the app's may share the session, and the commit
    still comes before the answer. A route may commit itself (before a background task that
    reads on its own session); the boundary then has nothing left to do.
    """
    async with unit_of_work(session):
        yield


@dataclass(frozen=True, slots=True)
class SessionDependencies:
    """The request's session dependencies over an app's own session factory
    (:func:`session_dependencies`): the module's, each the same, for an app without
    ``app.state.database``."""

    #: The session's LIFETIME, request-scoped (:func:`db_session`'s): ``Depends(deps.db_session)``.
    db_session: Callable[[], AsyncIterator[AsyncSession]]
    #: The app-wide boundary, function-scoped (:func:`commit_boundary`'s):
    #: ``FastAPI(dependencies=[Depends(deps.commit_boundary, scope="function")])``.
    commit_boundary: Callable[..., AsyncIterator[None]]
    #: A session of its own, committed with the route (:func:`request_unit_of_work`'s).
    request_unit_of_work: Callable[[], AsyncIterator[AsyncSession]]
    #: ``Depends(request_unit_of_work, scope="function")`` (:data:`request_session`'s).
    request_session: Any


def session_dependencies(sessions: Callable[[], async_sessionmaker[AsyncSession]]) -> SessionDependencies:
    """The request's session as FastAPI dependencies over the app's OWN session factory, read on
    every request — for an app that keeps no :class:`~eifi1_server_kit.database.Database` on
    ``app.state`` (keksdose's module-level factory, built on first use and rebound by its
    ``client`` fixture per test while one app serves the whole run)::

        _deps = session_dependencies(_get_session_factory)  # module-level: one per app
        get_db_session = _deps.db_session
        app = FastAPI(dependencies=[Depends(_deps.commit_boundary, scope="function")])

    The same unit of work as the module's: the lifetime request-scoped, the commit
    function-scoped, so a failing commit is the answer's 500. Build it ONCE: FastAPI shares a
    dependency between a route and the dependencies it uses by the function itself, so a second
    call's ``db_session`` would be a second session.
    """

    async def db_session() -> AsyncIterator[AsyncSession]:
        async with sessions()() as session:
            yield session

    async def commit_boundary(session: Annotated[AsyncSession, Depends(db_session)]) -> AsyncIterator[None]:
        async with unit_of_work(session):
            yield

    async def request_unit_of_work() -> AsyncIterator[AsyncSession]:
        async with sessions()() as session, unit_of_work(session):
            yield session

    return SessionDependencies(
        db_session=db_session,
        commit_boundary=commit_boundary,
        request_unit_of_work=request_unit_of_work,
        request_session=Depends(request_unit_of_work, scope="function"),
    )
