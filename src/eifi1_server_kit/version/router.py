"""``GET /health`` and ``GET /version`` as router factories: ``health_router``, ``version_router``.

Round A of the kit inventory (A9), behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``):
keksdose ``adapters/api/health_router.py`` and ``version_router.py``, Kurvenschmiede
``adapters/api/health_router.py``, Staunlabor's and kastlan's in ``main.py`` — the same two
answers four times::

    app.include_router(health_router(version=__version__), prefix="/api/v1")
    app.include_router(version_router(version=__version__, changelog=ROOT / "CHANGELOG.md"), prefix="/api/v1")

* ``GET /health`` → :class:`~eifi1_server_kit.version.HealthResponse` ``{status: "ok", version}``:
  the process answers, with no database and no account, so a probe costs nothing.
* ``GET /version?include_changelog=true`` → :class:`~eifi1_server_kit.version.VersionResponse`
  (keksdose's): the running version, its day, and every release of the changelog, parsed.
  ``include_changelog=false`` leaves the list empty — the shell's version string needs 20 bytes,
  not keksdose's 62,700 of release history — and the shape stays the same.

The changelog is read once, at the first request that asks for it, and kept for the router's
life; a missing file is an empty list. Both routes are public and in the OpenAPI schema.

No ``from __future__ import annotations`` here: FastAPI reads the routes' signatures.
"""

from collections.abc import Sequence
from pathlib import Path

from eifi1_server_kit.version.changelog import (
    ChangelogVersion,
    HealthResponse,
    VersionResponse,
    load_changelog,
    released_at,
)

try:
    from fastapi import APIRouter

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.version.router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["health_router", "version_router"]


def health_router(*, version: str, path: str = "/health", tags: Sequence[str] = ("health",)) -> APIRouter:
    """``GET /health`` answering ``{status: "ok", version}``. ``path`` for an app whose probe
    is elsewhere."""
    router = DeferredRouter(tags=list(tags))

    @router.get(path, response_model=HealthResponse)
    async def health() -> HealthResponse:
        """The process answers, and which version it runs."""
        return HealthResponse(version=version)

    return router


def version_router(
    *, version: str, changelog: Path | str | None, path: str = "/version", tags: Sequence[str] = ("version",)
) -> APIRouter:
    """``GET /version`` answering the running version, its day and the parsed changelog at
    ``changelog`` (``None``: none, the list always empty)."""
    router = DeferredRouter(tags=list(tags))
    read: list[list[ChangelogVersion]] = []

    def releases() -> list[ChangelogVersion]:
        if not read:
            read.append(load_changelog(changelog) if changelog is not None else [])
        return read[0]

    @router.get(path, response_model=VersionResponse)
    async def version_info(include_changelog: bool = True) -> VersionResponse:
        """The running version. Pass ``include_changelog=false`` to omit the release history,
        which is most of the response."""
        known = releases()
        return VersionResponse(
            version=version, released_at=released_at(version, known), changelog=known if include_changelog else []
        )

    return router
