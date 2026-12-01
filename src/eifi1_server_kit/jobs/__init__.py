"""The scheduler's calls: a route no account is behind, opened by ``X-Jobs-Token``.

``docs/billing-harmonization.md`` §14.7 in ``Eifi1/ui-kit``: a daily job — the trial and
grant end notices, and kastlan's every daily job — is ``POST /api/v1/ops/…``, called by a
Cloud Scheduler HTTP job. No account is behind the call, so there is no session and no
role: the caller proves it is the job with **a header, never a query parameter** (Cloud
Run's request log records the URL with its query), compared **in constant time** with the
app's ``<APP>_JOBS_TOKEN`` secret. Missing, wrong, or no token set: **401**, one answer for
all three; the last is logged too, because then the operator has something to do.

kastlan (``adapters/api/ops_router.py:35``) and Kurvenschmiede
(``adapters/api/ops_router.py:39``) each wrote that dependency; this is it once (round
0.34 S5). keksdose runs its jobs in-process and has no token route.

**The registry** (0.34, round B of the kit inventory): kastlan's ``JOBS`` and keksdose's
``keksdose.jobs.JOBS`` are one name → job table each, run by one route by name
(``POST /ops/jobs/{name}`` behind the token, keksdose's ``POST /admin/jobs/{id}/run`` behind
the admin), and Kurvenschmiede wrote one route per job. :class:`JobRegistry` is the table:
:class:`Job` (a name, the coroutine, what it does, its schedule as the deploy writes it),
:meth:`JobRegistry.run` (a name nobody registered is 404 ``job_unknown``, a job already
running in this process 409 ``job_running`` — keksdose's two extraction sweeps raced for the
same rows — and the answer a :class:`JobOutcome`, ``{job, done, complete}``) and
:meth:`JobRegistry.run_logged` (never raises: a local scheduler's and a start's way, kastlan's
``run_logged``). The route is ``eifi1_server_kit.jobs.router.jobs_router`` (the ``fastapi``
extra).
"""

from __future__ import annotations

import asyncio
import enum
import hmac
import logging
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, SecretStr
from starlette.requests import Request

__all__ = [
    "JOBS_TOKEN_HEADER",
    "JOB_NAME_PATTERN",
    "Job",
    "JobError",
    "JobErrorCode",
    "JobOutcome",
    "JobRegistry",
    "JobResult",
    "JobsSettings",
    "JobsTokenError",
    "check_jobs_token",
    "require_jobs_token",
]

logger = logging.getLogger("eifi1_server_kit.jobs")

#: The header the scheduler sends the token in (Cloud Scheduler's ``--headers``).
JOBS_TOKEN_HEADER = "X-Jobs-Token"


class JobsSettings(BaseModel):
    """The token setting, for the app's settings to INHERIT, so each reads its own
    variable (``KASTLAN_JOBS_TOKEN``, ``KURVENSCHMIEDE_JOBS_TOKEN``)::

        class Settings(BaseSettings, DemoSettings, BillingSettings, JobsSettings):
            model_config = SettingsConfigDict(env_prefix="KASTLAN_")
    """

    model_config = ConfigDict(from_attributes=True)

    #: The scheduler's token: Secret Manager in production, never a deploy literal. Unset —
    #: or blank, as an ``.env`` template leaves it — every token route answers 401.
    jobs_token: SecretStr | None = None


class JobsTokenError(ValueError):
    """The call isn't the scheduler's (→ 401): ``X-Jobs-Token`` missing or wrong, or no
    token set. One answer for the three, as kastlan's ``AuthError`` and Kurvenschmiede's
    ``HTTPException`` gave it; answered through
    :func:`~eifi1_server_kit.errors.install_contract_error_handlers`."""

    status_code: int = 401

    def __init__(self, detail: str = f"A valid {JOBS_TOKEN_HEADER} is required") -> None:
        super().__init__(detail)


def check_jobs_token(presented: str | None, expected: SecretStr | str | None) -> None:
    """Refuse unless ``presented`` — the request's ``X-Jobs-Token`` — is the app's token:
    :class:`JobsTokenError` (401) for a missing or wrong one, and for no token set (logged
    at WARNING: the operator's to fix). ``expected`` is the setting as the app holds it,
    a ``SecretStr`` (kastlan) or text (Kurvenschmiede's ``str = ""``); blank is unset.

    :func:`hmac.compare_digest` on BYTES: two ``str`` with a non-ASCII character raise
    ``TypeError`` there, which an unauthenticated caller could turn into a 500 at will.
    """
    secret = expected.get_secret_value() if isinstance(expected, SecretStr) else expected
    if secret is None or not secret.strip():
        logger.warning("a jobs route was called and no jobs token is set: refused")
        raise JobsTokenError
    if presented is None or not hmac.compare_digest(presented.encode("utf-8"), secret.encode("utf-8")):
        raise JobsTokenError


def require_jobs_token(token: Callable[[], SecretStr | str | None]) -> Callable[[Request], None]:
    """The FastAPI dependency for a token route, reading the app's token through ``token``
    at every call — so a test that sets the setting is heard::

        @router.post(
            "/ops/jobs/{name}",
            dependencies=[Depends(require_jobs_token(lambda: settings.jobs_token))],
        )

    It reads ``X-Jobs-Token`` from the request (Starlette's ``Request``, which FastAPI
    hands a dependency; the kit doesn't import FastAPI) and calls
    :func:`check_jobs_token`. So the header is not a parameter in the app's OpenAPI
    schema — nobody but the scheduler calls these routes.
    """

    def jobs_token_dependency(request: Request) -> None:
        check_jobs_token(request.headers.get(JOBS_TOKEN_HEADER), token())

    return jobs_token_dependency


# --- the registry (0.34) -----------------------------------------------------------------

#: A job's name, as its route and its scheduler name it: lower case, digits, ``-`` and ``_``,
#: starting with a letter — kastlan's ``legal-change-mails`` and keksdose's ``fx_refresh``.
JOB_NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"

_JOB_NAME = re.compile(JOB_NAME_PATTERN)


class JobErrorCode(enum.StrEnum):
    """The ``code`` of a job refusal."""

    #: No job of that name in the registry (→ 404).
    JOB_UNKNOWN = "job_unknown"
    #: The job is running in this process already (→ 409): a second run beside it would read
    #: the same rows (keksdose's two extraction sweeps).
    JOB_RUNNING = "job_running"


_JOB_STATUS = {JobErrorCode.JOB_UNKNOWN: 404, JobErrorCode.JOB_RUNNING: 409}


class JobError(ValueError):
    """A job refusal, ``{"detail": …, "code": …}`` at its status through
    :func:`~eifi1_server_kit.errors.install_contract_error_handlers`."""

    status_code: int = 404
    code: JobErrorCode

    def __init__(self, code: JobErrorCode, name: str) -> None:
        self.code = JobErrorCode(code)
        self.status_code = _JOB_STATUS[self.code]
        what = "No job" if self.code is JobErrorCode.JOB_UNKNOWN else "Already running: the job"
        super().__init__(f"{what} {name[:64]!r}")


@dataclass(frozen=True, slots=True)
class JobResult:
    """What a job may answer beside a plain count: ``done`` (rows changed, mails sent) and
    whether it finished — ``complete=False`` is "call me again": a batch that left work for
    the next run (the legal-change mail's 200)."""

    done: int = 0
    complete: bool = True


#: A job: a coroutine function of no arguments answering a count, a :class:`JobResult`, or
#: nothing (``None`` is 0, complete). It opens its own session (a job's, :func:`~eifi1_server_kit.database.background_session`)
#: and is idempotent: a scheduler's retry or a double run changes nothing.
type JobRun = Callable[[], Awaitable[int | JobResult | None]]


@dataclass(frozen=True, slots=True)
class Job:
    """One job of the app's :class:`JobRegistry`::

        Job("legal-change-mails", run_legal_change_mails, "The notice of a change to the terms", "0 7 * * *")

    ``schedule`` is the crontab line the deploy gives its scheduler (keksdose's ``JOB_SPECS``,
    kastlan's hour and minute): the kit does not run it, an app's local scheduler may read it,
    and an app's test may hold it to the deploy's files. A :class:`ValueError` for a name
    outside :data:`JOB_NAME_PATTERN`."""

    name: str
    run: JobRun
    #: What it does, for an admin's list and the log.
    description: str = ""
    #: The deploy's crontab line (``"0 7 * * *"``), or ``None`` for a job run by hand only.
    schedule: str | None = None

    def __post_init__(self) -> None:
        if not _JOB_NAME.fullmatch(self.name):
            raise ValueError(f"a job's name matches {JOB_NAME_PATTERN}: {self.name!r}")


class JobOutcome(BaseModel):
    """``POST /ops/jobs/{name}``'s answer: the job, how many rows it changed, and whether it
    finished (``False``: call it again). kastlan's ``JobRun`` with ``complete``. Counts, never
    who."""

    model_config = ConfigDict(extra="forbid")

    job: str
    done: int
    complete: bool = True


def _retrieved(task: asyncio.Task[JobOutcome]) -> None:
    """Read a run's failure off its task, so a run whose caller went away is logged once, as
    the job's, rather than as asyncio's "Task exception was never retrieved"."""
    if not task.cancelled() and (failure := task.exception()) is not None:
        logger.error("job %s failed: %s", task.get_name().removeprefix("job:"), type(failure).__name__)


def _outcome(name: str, answer: int | JobResult | None) -> JobOutcome:
    if isinstance(answer, JobResult):
        return JobOutcome(job=name, done=answer.done, complete=answer.complete)
    return JobOutcome(job=name, done=answer or 0)


class JobRegistry:
    """The app's jobs by name, in its order (0.34)::

        JOBS = JobRegistry(
            Job("billing-notices", billing_notices, "The trial and grant end notices", "0 6 * * *"),
            Job("legal-change-mails", legal_change_mails, "The legal-change notice", "0 7 * * *"),
        )

    ``iter``, ``len``, ``in`` and ``JOBS["name"]`` as a mapping's; a name given twice is a
    :class:`ValueError`. :meth:`run` runs one, refusing a second run of a job that is running
    in this process; :attr:`running` names those. Process-local, as every limiter in the kit:
    across instances the jobs' own idempotence is the guard."""

    __slots__ = ("_jobs", "_running")

    def __init__(self, *jobs: Job) -> None:
        by_name: dict[str, Job] = {}
        for job in jobs:
            if job.name in by_name:
                raise ValueError(f"the job {job.name!r} is registered twice")
            by_name[job.name] = job
        self._jobs = by_name
        self._running: dict[str, asyncio.Task[JobOutcome]] = {}

    def __iter__(self) -> Iterator[Job]:
        return iter(self._jobs.values())

    def __len__(self) -> int:
        return len(self._jobs)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._jobs

    def __getitem__(self, name: str) -> Job:
        return self._jobs[name]

    @property
    def names(self) -> tuple[str, ...]:
        """Every name, in the registry's order."""
        return tuple(self._jobs)

    @property
    def running(self) -> frozenset[str]:
        """The jobs running in this process now."""
        return frozenset(name for name, task in self._running.items() if not task.done())

    async def run(self, name: str) -> JobOutcome:
        """Run the job ``name`` and answer its :class:`JobOutcome`; logged with its counts.

        :class:`JobError` ``job_unknown`` (404) for a name nobody registered, ``job_running``
        (409) while it runs in this process already. The run is shielded: a caller that goes
        away (a scheduler's deadline, a closed tab) does not cancel it, and the guard holds
        until it ends. What the job raises is raised — over HTTP a 500, so the scheduler
        retries and shows it."""
        job = self._jobs.get(name)
        if job is None:
            raise JobError(JobErrorCode.JOB_UNKNOWN, name)
        if name in self.running:
            raise JobError(JobErrorCode.JOB_RUNNING, name)

        async def execute() -> JobOutcome:
            try:
                outcome = _outcome(name, await job.run())
            finally:
                self._running.pop(name, None)
            logger.info("job %s: done=%d complete=%s", name, outcome.done, outcome.complete)
            return outcome

        task = asyncio.create_task(execute(), name=f"job:{name}")
        self._running[name] = task
        task.add_done_callback(_retrieved)
        return await asyncio.shield(task)

    async def run_logged(self, name: str) -> JobOutcome | None:
        """:meth:`run`, never raising: a failure, an unknown name or a run beside a run is
        logged and answered ``None`` — a local scheduler's and an app start's way (kastlan's
        ``run_logged``): the next run retries, and the app serves meanwhile."""
        try:
            return await self.run(name)
        except Exception:
            logger.exception("job %s failed", name)
            return None
