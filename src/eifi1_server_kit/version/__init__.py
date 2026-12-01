"""The running version, its changelog and the health check (0.33, round A of the kit inventory
A9): the answers of ``GET /health`` and ``GET /version`` every app wrote.

* :func:`parse_changelog`, :func:`load_changelog` — a CHANGELOG.md as releases, sections and
  bullets (keksdose's parser, continuation lines joined);
* :class:`ChangelogVersion`, :class:`ChangelogSection`, :class:`VersionResponse`,
  :class:`HealthResponse` — the wire shapes, keksdose's, which the ui-kit's ``ReleaseNotes``
  reads as they come;
* :func:`released_at` — the running version's day.

The two routes are :mod:`eifi1_server_kit.version.router` (the ``fastapi`` extra):
``health_router`` and ``version_router``. Layer 1 here: Pydantic and the standard library.
"""

from eifi1_server_kit.version.changelog import (
    ChangelogSection,
    ChangelogVersion,
    HealthResponse,
    VersionResponse,
    load_changelog,
    parse_changelog,
    released_at,
)

__all__ = [
    "ChangelogSection",
    "ChangelogVersion",
    "HealthResponse",
    "VersionResponse",
    "load_changelog",
    "parse_changelog",
    "released_at",
]
