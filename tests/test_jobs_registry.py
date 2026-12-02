"""The job registry and its one route (0.34, round B of the kit inventory): kastlan's ``JOBS`` and
``POST /ops/jobs/{name}``, keksdose's ``keksdose.jobs.JOBS`` and its admin's "run now" guard
against a second run beside a first.

No ``from __future__ import annotations``: the app's dependencies below are read by FastAPI.
"""

import asyncio
import importlib
import logging
import sys
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException, Request

from eifi1_server_kit.app_routes import DeferredRouter, mount
from eifi1_server_kit.errors import install_contract_error_handlers
from eifi1_server_kit.jobs import (
    JOBS_TOKEN_HEADER,
    Job,
    JobError,
    JobErrorCode,
    JobOutcome,
    JobRegistry,
    JobResult,
    require_jobs_token,
)
from eifi1_server_kit.jobs.router import jobs_router

TOKEN = "jobs-token"


class Gate:
    """A job that waits until the test opens it, counting its runs."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.open = asyncio.Event()
        self.runs = 0

    async def __call__(self) -> int:
        self.runs += 1
        self.started.set()
        await self.open.wait()
        return 3


async def counted() -> int:
    return 7


async def batched() -> JobResult:
    return JobResult(done=200, complete=False)


async def nothing() -> None:
    return None


async def broken() -> int:
    raise RuntimeError("the provider is down")


def registry(*extra: Job) -> JobRegistry:
    return JobRegistry(
        Job("billing-notices", counted, "The trial and grant end notices", "0 6 * * *"),
        Job("legal-change-mails", batched),
        Job("noop", nothing),
        Job("broken", broken),
        *extra,
    )


# ── The registry ────────────────────────────────────────────────────────────


def test_a_job_is_named_as_its_route_names_it() -> None:
    for good in ("legal-change-mails", "fx_refresh", "a"):
        assert Job(good, counted).name == good
    for bad in ("Legal", "1st", "with space", "", "x" * 65, "a/b"):
        with pytest.raises(ValueError, match="matches"):
            Job(bad, counted)


def test_the_registry_reads_as_a_mapping_in_its_order() -> None:
    jobs = registry()
    assert jobs.names == ("billing-notices", "legal-change-mails", "noop", "broken")
    assert len(jobs) == 4 and [job.name for job in jobs] == list(jobs.names)
    assert "noop" in jobs and "nope" not in jobs and 3 not in jobs
    assert jobs["billing-notices"].schedule == "0 6 * * *"
    assert jobs["billing-notices"].description == "The trial and grant end notices"
    with pytest.raises(ValueError, match="registered twice"):
        JobRegistry(Job("noop", nothing), Job("noop", counted))


async def test_a_run_answers_the_count_or_the_result(caplog: pytest.LogCaptureFixture) -> None:
    jobs = registry()
    with caplog.at_level(logging.INFO, logger="eifi1_server_kit.jobs"):
        assert await jobs.run("billing-notices") == JobOutcome(job="billing-notices", done=7, complete=True)
    assert "job billing-notices: done=7 complete=True" in caplog.text
    assert await jobs.run("legal-change-mails") == JobOutcome(job="legal-change-mails", done=200, complete=False)
    assert await jobs.run("noop") == JobOutcome(job="noop", done=0)
    assert jobs.running == frozenset()


async def test_an_unknown_job_is_refused() -> None:
    with pytest.raises(JobError) as refused:
        await registry().run("nope")
    assert refused.value.code is JobErrorCode.JOB_UNKNOWN and refused.value.status_code == 404
    assert str(refused.value) == "No job 'nope'"


async def test_a_job_runs_once_at_a_time_in_a_process() -> None:
    gate = Gate()
    jobs = registry(Job("sweep", gate))
    first = asyncio.create_task(jobs.run("sweep"))
    await gate.started.wait()
    assert jobs.running == {"sweep"}
    with pytest.raises(JobError) as refused:
        await jobs.run("sweep")
    assert refused.value.code is JobErrorCode.JOB_RUNNING and refused.value.status_code == 409
    assert await jobs.run("noop") == JobOutcome(job="noop", done=0), "another job runs beside it"
    gate.open.set()
    assert (await first).done == 3
    assert jobs.running == frozenset() and gate.runs == 1
    assert (await jobs.run("sweep")).done == 3


async def test_a_failure_is_raised_and_ends_the_run() -> None:
    jobs = registry()
    with pytest.raises(RuntimeError, match="provider is down"):
        await jobs.run("broken")
    assert jobs.running == frozenset()


async def test_a_caller_that_goes_away_does_not_cancel_the_run(caplog: pytest.LogCaptureFixture) -> None:
    gate = Gate()
    failing = Gate()

    async def fails_after_the_gate() -> int:
        await failing()
        raise RuntimeError("late")

    jobs = registry(Job("sweep", gate), Job("late", fails_after_the_gate))
    waiter = asyncio.create_task(jobs.run("sweep"))
    late = asyncio.create_task(jobs.run("late"))
    await gate.started.wait()
    await failing.started.wait()
    waiter.cancel()
    late.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    with pytest.raises(asyncio.CancelledError):
        await late
    assert jobs.running == {"sweep", "late"}, "the runs go on"
    with caplog.at_level(logging.INFO, logger="eifi1_server_kit.jobs"):
        gate.open.set()
        failing.open.set()
        while jobs.running:
            await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert "job sweep: done=3" in caplog.text
    assert "job late failed: RuntimeError" in caplog.text


async def test_a_run_cancelled_itself_is_no_failure_to_report(caplog: pytest.LogCaptureFixture) -> None:
    gate = Gate()
    jobs = registry(Job("sweep", gate))
    waiter = asyncio.create_task(jobs.run("sweep"))
    await gate.started.wait()
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.jobs"):
        jobs._running["sweep"].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        await asyncio.sleep(0)
    assert caplog.text == "" and jobs.running == frozenset()


async def test_run_logged_never_raises(caplog: pytest.LogCaptureFixture) -> None:
    jobs = registry()
    assert await jobs.run_logged("billing-notices") == JobOutcome(job="billing-notices", done=7)
    with caplog.at_level(logging.ERROR, logger="eifi1_server_kit.jobs"):
        assert await jobs.run_logged("broken") is None
        assert await jobs.run_logged("nope") is None
    assert "job broken failed" in caplog.text and "job nope failed" in caplog.text


# ── The route ───────────────────────────────────────────────────────────────


def app_for(jobs: JobRegistry | None = None, **options: object) -> FastAPI:
    app = FastAPI()
    guard = require_jobs_token(lambda: TOKEN)
    router = jobs_router(jobs or registry(), guards=(guard,), **options)  # type: ignore[arg-type]
    assert isinstance(router, DeferredRouter)
    mount(app, router, prefix="/api/v1")
    install_contract_error_handlers(app)
    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app_for(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as made:
        yield made


async def test_the_scheduler_runs_a_job_by_name(client: httpx.AsyncClient) -> None:
    answer = await client.post("/api/v1/ops/jobs/legal-change-mails", headers={JOBS_TOKEN_HEADER: TOKEN})
    assert answer.status_code == 200
    assert answer.json() == {"job": "legal-change-mails", "done": 200, "complete": False}


async def test_only_the_scheduler(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/v1/ops/jobs/noop")).status_code == 401
    wrong = await client.post("/api/v1/ops/jobs/noop", headers={JOBS_TOKEN_HEADER: "guess"})
    assert wrong.status_code == 401


async def test_the_refusals_are_coded(client: httpx.AsyncClient) -> None:
    unknown = await client.post("/api/v1/ops/jobs/nope", headers={JOBS_TOKEN_HEADER: TOKEN})
    assert unknown.status_code == 404 and unknown.json() == {"detail": "No job 'nope'", "code": "job_unknown"}
    failed = await client.post("/api/v1/ops/jobs/broken", headers={JOBS_TOKEN_HEADER: TOKEN})
    assert failed.status_code == 500


async def test_a_second_call_beside_a_running_one_is_a_409() -> None:
    gate = Gate()
    app = app_for(registry(Job("sweep", gate)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        first = asyncio.create_task(client.post("/api/v1/ops/jobs/sweep", headers={JOBS_TOKEN_HEADER: TOKEN}))
        await gate.started.wait()
        second = await client.post("/api/v1/ops/jobs/sweep", headers={JOBS_TOKEN_HEADER: TOKEN})
        assert second.status_code == 409 and second.json()["code"] == "job_running"
        gate.open.set()
        assert (await first).json() == {"job": "sweep", "done": 3, "complete": True}


def _request_registry(request: Request) -> JobRegistry:
    jobs: JobRegistry = request.app.state.jobs
    return jobs


async def test_the_registry_may_be_the_apps_and_an_admin_its_guard() -> None:
    """keksdose's "run now": the same route behind the admin, the registry built with the app."""

    async def admin(x_role: Annotated[str | None, Header()] = None) -> None:
        if x_role != "admin":
            raise HTTPException(403, "Admins only")

    app = FastAPI()
    app.state.jobs = registry()
    mount(
        app,
        jobs_router(_request_registry, guards=(admin,), prefix="/admin", tags=("admin",)),
        prefix="/api/v1",
    )
    install_contract_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/v1/admin/jobs/noop")).status_code == 403
        ran = await client.post("/api/v1/admin/jobs/billing-notices", headers={"X-Role": "admin"})
        assert ran.json() == {"job": "billing-notices", "done": 7, "complete": True}
    schema = app.openapi()["paths"]["/api/v1/admin/jobs/{name}"]["post"]
    assert schema["tags"] == ["admin"] and {"404", "409"} <= set(schema["responses"])


def test_a_route_nobody_guards_is_refused() -> None:
    with pytest.raises(ValueError, match="needs a guard"):
        jobs_router(registry(), guards=())
    with pytest.raises(ValueError, match="needs a guard"):
        jobs_router(_request_registry, guards=[])


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.jobs.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(ImportError, match=r"install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]"):
        importlib.import_module("eifi1_server_kit.jobs.router")
