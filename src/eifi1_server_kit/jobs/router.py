"""The app's jobs over HTTP: ``POST /ops/jobs/{name}``, one route for the whole registry (0.34).

Round B of the kit inventory, behind the ``fastapi`` extra (``eifi1-server-kit[fastapi]``).
kastlan's ``adapters/api/ops_router.py`` (``POST /ops/jobs/{name}`` behind the jobs token, one
Cloud Scheduler HTTP job per name) and keksdose's ``POST /admin/jobs/{job_id}/run`` (the admin's
"run now") were one route over one registry each; Kurvenschmiede wrote one route per job
(``/ops/billing-notices``, ``/ops/legal-changes``). The app passes its
:class:`~eifi1_server_kit.jobs.JobRegistry` and its guards, and mounts the router as its own::

    router = jobs_router(JOBS, guards=(require_jobs_token(lambda: get_settings().jobs_token),))
    mount(app, router, prefix="/api/v1")
    install_contract_error_handlers(app)

``POST /jobs/{name}`` → :class:`~eifi1_server_kit.jobs.JobOutcome` ``{job, done, complete}``,
awaited to its end (a job a scheduler calls is under its request timeout; a longer one is
split in batches and answers ``complete: false``). 404 ``job_unknown``, 409 ``job_running``;
what the job raises is the app's 500, so the scheduler retries and shows it. **At least one
guard**: a job route nobody guards would run the app's jobs for anybody, so the factory
refuses to build one (:class:`ValueError`). The scheduler's guard is
:func:`~eifi1_server_kit.jobs.require_jobs_token`; an admin's "run now" is the same factory
with the app's admin dependency and its own prefix.

No ``from __future__ import annotations`` here, on purpose: the parameters'
``Depends(registry)`` name the factory's locals, which FastAPI cannot resolve from a string.
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Any

from eifi1_server_kit.jobs import JobOutcome, JobRegistry

try:
    from fastapi import APIRouter, Depends

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.jobs.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["jobs_router"]


def _dependency(registry: JobRegistry | Callable[..., JobRegistry]) -> Callable[..., JobRegistry]:
    """The registry as a dependency: a fixed one answered as it is, a dependency kept."""
    if isinstance(registry, JobRegistry):
        return lambda: registry
    return registry


def jobs_router(
    registry: JobRegistry | Callable[..., JobRegistry],
    *,
    guards: Sequence[Callable[..., Any]],
    prefix: str = "/ops",
    tags: Sequence[str] = ("ops",),
) -> APIRouter:
    """``POST /jobs/{name}`` on ``DeferredRouter(prefix=prefix, tags=tags)``, with ``guards`` as
    the router's dependencies. ``registry`` is the app's :class:`~eifi1_server_kit.jobs.JobRegistry`,
    or a dependency answering it, for a registry built where the app is::

        def app_jobs(request: Request) -> JobRegistry:
            return request.app.state.jobs

    A :class:`ValueError` without a guard."""
    if not guards:
        raise ValueError(
            "a jobs route needs a guard: require_jobs_token(...) for a scheduler, the admin's for a person"
        )

    source = _dependency(registry)
    router = DeferredRouter(prefix=prefix, tags=list(tags), dependencies=[Depends(guard) for guard in guards])

    @router.post(
        "/jobs/{name}",
        response_model=JobOutcome,
        responses={404: {"description": "No such job (`job_unknown`)"}, 409: {"description": "`job_running`"}},
    )
    async def run_job(name: str, jobs: Annotated[JobRegistry, Depends(source)]) -> JobOutcome:
        """Run one job of the registry now, and answer how many rows it changed and whether it
        finished (``complete: false``: call it again)."""
        return await jobs.run(name)

    return router
