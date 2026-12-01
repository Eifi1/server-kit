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
The ``fastapi`` extra, and a FastAPI whose ``Depends`` takes ``scope=`` (every app's does).

No ``from __future__ import annotations``: FastAPI reads these signatures.
"""

import inspect
from collections.abc import AsyncIterator
from typing import Annotated, cast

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
from sqlalchemy.ext.asyncio import AsyncSession

from eifi1_server_kit.database.engine import Database, unit_of_work

__all__ = [
    "DATABASE_STATE",
    "DbSession",
    "RequestSession",
    "commit_boundary",
    "database_of",
    "db_session",
    "request_session",
    "request_unit_of_work",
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
