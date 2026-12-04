"""The app's database, the ``sql`` extra (0.33): the settings, the engine, the sessions and the
unit of work every app wrote for itself.

Round A of the kit inventory (A2): Staunlabor's ``Database`` and ``request_session``,
keksdose's ``commit_boundary``, ``background_session`` and ``release_for_long_wait``,
Kurvenschmiede's ``ensure_reachable``, kastlan's engine — one engine and one unit of work,
written once:

* :class:`DatabaseSettings` — ``database_url`` and the small shared pool, for the app's
  settings to inherit;
* :class:`Database` — the engine and its sessions, one per app on ``app.state.database``;
  :meth:`Database.unit_of_work`, :meth:`Database.ensure_reachable`;
* :func:`unit_of_work` — commit on a clean end, roll back on a raise;
* :func:`background_session` and :func:`release_for_long_wait` — a job's one connection (on the
  app's own engine function, 0.35), and letting it go during a long wait;
* :func:`create_database_engine` — the engine alone;
* :func:`owe` and :func:`owe_on_rollback` (``database.after_commit``) — work owed once the
  transaction commits, or once it does not, correct across savepoints; :func:`owe_before_commit`
  (0.34) the step that asks the database last, at the outermost commit only.

The request's session as FastAPI dependencies, function-scoped, is
:mod:`eifi1_server_kit.database.dependencies` (the ``fastapi`` extra too); the schema-drift
check at boot, advisory or refusing, :mod:`eifi1_server_kit.database.schema` (the app's Alembic,
read lazily); the app's tests on PostgreSQL, :mod:`eifi1_server_kit.database.testing` (a pytest
plugin). The kit's stores flush and never commit: the commit is the unit of work's.
"""

from eifi1_server_kit.database.after_commit import Send, Step, owe, owe_before_commit, owe_on_rollback
from eifi1_server_kit.database.engine import (
    Database,
    DatabaseSettings,
    DatabaseUnreachableError,
    background_session,
    create_database_engine,
    release_for_long_wait,
    unit_of_work,
)

__all__ = [
    "Database",
    "DatabaseSettings",
    "DatabaseUnreachableError",
    "Send",
    "Step",
    "background_session",
    "create_database_engine",
    "owe",
    "owe_before_commit",
    "owe_on_rollback",
    "release_for_long_wait",
    "unit_of_work",
]
