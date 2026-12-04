"""OpenTelemetry metrics (``eifi1_server_kit.metrics``, 0.34, round C of the kit inventory):
keksdose's generic instruments and the hooks for an app's own, all against the SDK's in-memory
reader — no exporter thread, no network. The OTLP exporter is a stand-in that only records.

No ``from __future__ import annotations``: the routes below are read by FastAPI.
"""

import asyncio
import importlib
import io
import logging
import os
import socket
import subprocess
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from opentelemetry import metrics as otel_metrics
from opentelemetry.exporter.otlp.proto.http import metric_exporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    ConsoleMetricExporter,
    HistogramDataPoint,
    InMemoryMetricReader,
    MetricExporter,
    MetricExportResult,
    MetricsData,
    NumberDataPoint,
)
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool
from starlette.types import Message, Receive, Scope, Send

from eifi1_server_kit import metrics
from eifi1_server_kit.metrics import (
    CLIENT_CLOSED_REQUEST,
    HTTP_BUCKETS,
    CapturedMetrics,
    Counter,
    Gauge,
    Histogram,
    MetricsMiddleware,
    MetricsSettings,
    SnapshotGauges,
    UpDownCounter,
    capture_metrics,
    flush_metrics,
    instrument_engine,
    metrics_enabled,
    one_shot_metrics,
    parse_otlp_headers,
    record_missed_job,
    register_scheduler,
    setup_metrics,
    shutdown_metrics,
    track_job,
)
from eifi1_server_kit.request_log import method_label


@pytest.fixture(autouse=True)
def _metrics_off() -> Iterator[None]:
    """Every test starts and ends with metrics off, whatever it left live."""
    shutdown_metrics()
    yield
    shutdown_metrics()


def _number(points: Sequence[Any]) -> NumberDataPoint:
    (point,) = points
    assert isinstance(point, NumberDataPoint)
    return point


def _histogram(points: Sequence[Any]) -> HistogramDataPoint:
    (point,) = points
    assert isinstance(point, HistogramDataPoint)
    return point


def _resource(captured: CapturedMetrics) -> dict[str, Any]:
    data = captured.reader.get_metrics_data()
    assert data is not None
    return dict(data.resource_metrics[0].resource.attributes)


class _Exports(MetricExporter):
    """The OTLP exporter's stand-in: what it was built with, and every batch it was handed."""

    built: list[dict[str, Any]] = []  # noqa: RUF012 - the class collects across instances on purpose
    batches: list[MetricsData] = []  # noqa: RUF012

    def __init__(self, *, endpoint: str, headers: dict[str, str] | None) -> None:
        super().__init__()
        _Exports.built.append({"endpoint": endpoint, "headers": headers})

    def export(self, metrics_data: MetricsData, timeout_millis: float = 10_000, **_kwargs: Any) -> MetricExportResult:
        _Exports.batches.append(metrics_data)
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Any) -> None:
        return None


@pytest.fixture
def exports(monkeypatch: pytest.MonkeyPatch) -> type[_Exports]:
    monkeypatch.setattr(metric_exporter, "OTLPMetricExporter", _Exports)
    _Exports.built, _Exports.batches = [], []
    return _Exports


def _exported_names(batches: Sequence[MetricsData]) -> set[str]:
    return {
        metric.name
        for batch in batches
        for resource_metrics in batch.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }


def _exported_resource(batches: Sequence[MetricsData]) -> dict[str, Any]:
    return dict(batches[-1].resource_metrics[0].resource.attributes)


# --- setup ---------------------------------------------------------------------------------


def test_metrics_are_off_by_default_and_record_nothing() -> None:
    assert setup_metrics(MetricsSettings(), namespace="app") is False
    assert metrics_enabled() is False
    flush_metrics()
    register_scheduler(None)
    shutdown_metrics()


def test_on_without_an_exporter_stays_off_and_says_so(caplog: pytest.LogCaptureFixture) -> None:
    settings = MetricsSettings(metrics_enabled=True, metrics_otlp_endpoint="")
    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.metrics"):
        assert setup_metrics(settings, namespace="app") is False
    assert "no exporter is configured" in caplog.text
    assert metrics_enabled() is False


@pytest.mark.parametrize("namespace", ["", "Keksdose", "1app", "kd-api", "a" * 33])
def test_a_namespace_outside_the_pattern_is_refused(namespace: str) -> None:
    with pytest.raises(ValueError, match="a metrics namespace matches"):
        setup_metrics(MetricsSettings(), namespace=namespace, reader=InMemoryMetricReader())


def test_setup_is_idempotent_and_keeps_the_first_reader() -> None:
    first = InMemoryMetricReader()
    assert setup_metrics(MetricsSettings(), namespace="app", reader=first) is True
    second = InMemoryMetricReader()
    assert setup_metrics(MetricsSettings(), namespace="other", reader=second) is True
    assert CapturedMetrics(second).names() == frozenset()
    assert "app.scheduler.up" in CapturedMetrics(first).names()


def test_the_resource_names_the_service_its_instance_and_environment() -> None:
    with capture_metrics("keksdose", MetricsSettings(metrics_environment="prod")) as captured:
        attributes = _resource(captured)
    assert attributes["service.name"] == "keksdose-api"
    assert attributes["service.namespace"] == "keksdose"
    assert attributes["service.instance.id"] == f"{socket.gethostname()}-{os.getpid()}"
    assert attributes["deployment.environment"] == "prod"


def test_the_settings_service_name_wins_over_the_callers() -> None:
    reader = InMemoryMetricReader()
    setup_metrics(MetricsSettings(), namespace="kd", service_name="kd-jobs", instance_id="job:x", reader=reader)
    assert _resource(CapturedMetrics(reader))["service.name"] == "kd-jobs"
    assert _resource(CapturedMetrics(reader))["service.instance.id"] == "job:x"
    shutdown_metrics()
    reader = InMemoryMetricReader()
    setup_metrics(
        MetricsSettings(metrics_service_name="kd-special"), namespace="kd", service_name="kd-jobs", reader=reader
    )
    assert _resource(CapturedMetrics(reader))["service.name"] == "kd-special"


def test_the_otlp_exporter_pushes_to_the_endpoint_with_the_decoded_headers(exports: type[_Exports]) -> None:
    settings = MetricsSettings(
        metrics_enabled=True,
        metrics_otlp_endpoint="http://127.0.0.1:4318/v1/metrics",
        metrics_otlp_headers=SecretStr("Authorization=Basic%20aWQ6dG9rZW4=, X-Scope=app"),
        metrics_export_interval_seconds=3600,
    )
    assert setup_metrics(settings, namespace="app") is True
    assert exports.built == [
        {
            "endpoint": "http://127.0.0.1:4318/v1/metrics",
            "headers": {"Authorization": "Basic aWQ6dG9rZW4=", "X-Scope": "app"},
        }
    ]
    assert exports.batches == []
    flush_metrics()
    assert "app.scheduler.up" in _exported_names(exports.batches)


def test_no_headers_leave_the_exporter_to_its_own(exports: type[_Exports]) -> None:
    settings = MetricsSettings(metrics_enabled=True, metrics_export_interval_seconds=3600)
    assert setup_metrics(settings, namespace="app") is True
    assert exports.built == [{"endpoint": "http://127.0.0.1:4318/v1/metrics", "headers": None}]


def test_the_headers_are_never_in_the_settings_repr() -> None:
    settings = MetricsSettings(metrics_otlp_headers=SecretStr("Authorization=Basic secret"))
    assert "secret" not in repr(settings)


def test_the_console_exporter_prints_an_export(monkeypatch: pytest.MonkeyPatch) -> None:
    printed = io.StringIO()
    monkeypatch.setattr(metrics, "ConsoleMetricExporter", lambda: ConsoleMetricExporter(out=printed))
    settings = MetricsSettings(
        metrics_enabled=True,
        metrics_otlp_endpoint="",
        metrics_console_export=True,
        metrics_export_interval_seconds=3600,
    )
    assert setup_metrics(settings, namespace="app") is True
    flush_metrics()
    assert "app.scheduler.up" in printed.getvalue()


@pytest.mark.parametrize(
    ("raw", "parsed"),
    [
        ("", {}),
        ("Authorization=Basic%20aWQ6dG9rZW4=", {"Authorization": "Basic aWQ6dG9rZW4="}),
        ("a=b==, c = d ,", {"a": "b==", "c": "d"}),
        ("no-equals,=no-key,k=v", {"k": "v"}),
    ],
)
def test_otlp_headers_keep_base64_padding_and_are_percent_decoded(raw: str, parsed: dict[str, str]) -> None:
    assert parse_otlp_headers(raw) == parsed


def test_a_failing_flush_or_shutdown_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError("gateway down")

    setup_metrics(MetricsSettings(), namespace="app", reader=InMemoryMetricReader())
    with monkeypatch.context() as patch:
        patch.setattr(MeterProvider, "force_flush", fail)
        patch.setattr(MeterProvider, "shutdown", fail)
        flush_metrics()
        shutdown_metrics()
    assert metrics_enabled() is False


def test_the_global_provider_is_left_alone_so_fastapi_s_own_http_metrics_stay_off() -> None:
    with capture_metrics("app"):
        assert not isinstance(otel_metrics.get_meter_provider(), MeterProvider)


def test_without_opentelemetry_the_module_names_its_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.metrics", raising=False)
    for name in [name for name in sys.modules if name == "opentelemetry" or name.startswith("opentelemetry.")]:
        monkeypatch.setitem(sys.modules, name, None)
    with pytest.raises(ImportError, match=r"metrics needs OpenTelemetry: .*eifi1-server-kit\[otel\]"):
        importlib.import_module("eifi1_server_kit.metrics")


def test_metrics_load_no_web_framework_and_no_database_and_the_base_no_opentelemetry() -> None:
    """A Cloud Run Job's process imports the metrics without FastAPI or SQLAlchemy, and the base
    install — the request log the middleware reads its route from included — never imports
    OpenTelemetry. Fresh interpreters, so nothing another test imported counts."""
    probe = "import sys, {module}; print(sorted({{name.split('.')[0] for name in sys.modules}} & {names}))"
    for module, names in (
        ("eifi1_server_kit.metrics", {"fastapi", "sqlalchemy"}),
        ("eifi1_server_kit.request_log, eifi1_server_kit.settings, eifi1_server_kit.jobs", {"opentelemetry"}),
    ):
        command = [sys.executable, "-c", probe.format(module=module, names=names)]
        assert subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip() == "[]"


# --- one-shot jobs -------------------------------------------------------------------------


def test_a_one_shot_job_exports_under_a_stable_instance_even_when_it_fails(exports: type[_Exports]) -> None:
    settings = MetricsSettings(metrics_enabled=True, metrics_export_interval_seconds=3600)

    async def failing_job() -> None:
        async with track_job("fx_refresh"):
            raise RuntimeError("rates unreachable")

    with pytest.raises(RuntimeError), one_shot_metrics(settings, namespace="kd", job="fx_refresh") as live:
        assert live is True
        asyncio.run(failing_job())
    assert metrics_enabled() is False
    assert "kd.job.runs" in _exported_names(exports.batches)
    resource = _exported_resource(exports.batches)
    assert resource["service.name"] == "kd-jobs"
    assert resource["service.instance.id"] == "job:fx_refresh"


def test_a_one_shot_job_without_metrics_runs_all_the_same() -> None:
    with one_shot_metrics(MetricsSettings(), namespace="kd", job="fx_refresh") as live:
        assert live is False


# --- HTTP ----------------------------------------------------------------------------------


def _app() -> FastAPI:
    app = FastAPI()
    router = APIRouter(prefix="/things")

    @router.get("/{thing_id}")
    async def read_thing(thing_id: int) -> dict[str, int]:
        return {"id": thing_id}

    @router.get("/{thing_id}/crash")
    async def crash(thing_id: int) -> None:
        raise LookupError("gone")

    app.include_router(router, prefix="/api/v1")
    app.add_middleware(MetricsMiddleware)
    return app


async def _send(app: Any, method: str, url: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url)


async def test_a_request_is_labelled_by_its_route_template_never_its_path() -> None:
    app = _app()
    with capture_metrics("app") as captured:
        for thing_id in (1, 2, 3):
            assert (await _send(app, "GET", f"/api/v1/things/{thing_id}")).status_code == 200
    route = {"http.request.method": "GET", "http.route": "/api/v1/things/{thing_id}"}
    assert _number(captured.points("http.server.requests", route)).value == 3
    assert _number(captured.points("http.server.requests", route)).attributes == {
        **route,
        "http.response.status_code": 200,
    }
    duration = _histogram(captured.points("http.server.request.duration", route))
    assert duration.count == 3
    assert tuple(duration.explicit_bounds) == HTTP_BUCKETS
    assert dict(duration.attributes or {}) == route, "latency is not split by status"
    assert _number(captured.points("http.server.active_requests")).value == 0


async def test_an_unmatched_path_and_an_invented_method_are_bounded_labels() -> None:
    app = _app()
    with capture_metrics("app") as captured:
        assert (await _send(app, "GET", "/wp-admin/setup.php")).status_code == 404
        assert (await _send(app, "PROPFIND", "/api/v1/things/1")).status_code == 405
    assert _number(captured.points("http.server.requests", {"http.route": "unmatched"})).value == 1
    other = _number(captured.points("http.server.requests", {"http.request.method": "OTHER"}))
    assert other.attributes is not None
    assert other.attributes["http.route"] == "/api/v1/things/{thing_id}"
    assert method_label("PROPFIND") == "OTHER"


async def test_an_exception_is_counted_and_the_request_leaves_the_in_flight_count() -> None:
    app = _app()
    with capture_metrics("app") as captured:
        assert (await _send(app, "GET", "/api/v1/things/1/crash")).status_code == 500
    assert _number(captured.points("http.server.exceptions", {"exception.type": "LookupError"})).value == 1
    crashed = {"http.route": "/api/v1/things/{thing_id}/crash", "http.response.status_code": 500}
    assert _number(captured.points("http.server.requests", crashed)).value == 1
    assert _number(captured.points("http.server.active_requests")).value == 0


def _raising_app(error: BaseException, *, answer_first: bool) -> Any:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if answer_first:
            await send({"type": "http.response.start", "status": 200, "headers": []})
        raise error

    return MetricsMiddleware(app)


def _http_scope() -> Scope:
    return {"type": "http", "method": "GET", "path": "/api/v1/export", "headers": []}


async def _drive(app: Any, scope: Scope) -> list[Message]:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return sent


async def test_a_client_gone_before_the_answer_is_499_and_after_it_keeps_its_status() -> None:
    with capture_metrics("app") as captured:
        with pytest.raises(asyncio.CancelledError):
            await _drive(_raising_app(asyncio.CancelledError(), answer_first=False), _http_scope())
        with pytest.raises(asyncio.CancelledError):
            await _drive(_raising_app(asyncio.CancelledError(), answer_first=True), _http_scope())
    closed = captured.points("http.server.requests", {"http.response.status_code": CLIENT_CLOSED_REQUEST})
    assert _number(closed).value == 1
    assert _number(captured.points("http.server.requests", {"http.response.status_code": 200})).value == 1
    assert captured.points("http.server.exceptions") == []


async def test_the_middleware_passes_everything_through_while_off_and_other_scopes_always() -> None:
    app = _app()
    assert (await _send(app, "GET", "/api/v1/things/7")).json() == {"id": 7}
    seen: list[str] = []

    async def lifespan_app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["type"])

    with capture_metrics("app") as captured:
        await _drive(MetricsMiddleware(lifespan_app), {"type": "lifespan"})
    assert seen == ["lifespan"]
    assert captured.points("http.server.requests") == []


# --- jobs ----------------------------------------------------------------------------------


async def test_a_job_s_run_duration_and_last_success_are_recorded() -> None:
    with capture_metrics("kd") as captured:
        async with track_job("fx_refresh") as run:
            assert run.outcome is None
    assert run.outcome == "ok"
    assert run.error is None
    assert run.seconds >= 0
    assert _number(captured.points("kd.job.runs", {"job_name": "fx_refresh", "outcome": "ok"})).value == 1
    assert _histogram(captured.points("kd.job.duration", {"job_name": "fx_refresh"})).count == 1
    last = _number(captured.points("kd.job.last_success.timestamp", {"job_name": "fx_refresh"}))
    assert abs(last.value - datetime.now(UTC).timestamp()) < 60


async def test_a_failed_job_is_counted_raised_and_leaves_the_last_success_alone() -> None:
    with capture_metrics("kd") as captured, pytest.raises(RuntimeError, match="no rates"):
        async with track_job("fx_refresh") as run:
            raise RuntimeError("no rates")
    assert run.outcome == "error"
    assert isinstance(run.error, RuntimeError)
    assert _number(captured.points("kd.job.runs", {"outcome": "error"})).value == 1
    assert captured.points("kd.job.last_success.timestamp") == []


async def test_a_cancelled_job_is_not_counted() -> None:
    with capture_metrics("kd") as captured, pytest.raises(asyncio.CancelledError):
        async with track_job("fx_refresh") as run:
            raise asyncio.CancelledError
    assert run.outcome is None
    assert captured.points("kd.job.runs") == []


def test_a_missed_run_is_counted_beside_the_others_with_no_time_and_no_success() -> None:
    """keksdose's APScheduler listener (``scheduler._on_job_missed``) on the public name: the
    run counter by ``outcome="missed"``, a duration of 0 s, the last success untouched."""
    record_missed_job("recurring")  # off: nothing, and no error
    with capture_metrics("kd") as captured:
        record_missed_job("recurring")
    assert _number(captured.points("kd.job.runs", {"job_name": "recurring", "outcome": "missed"})).value == 1
    duration = _histogram(captured.points("kd.job.duration", {"job_name": "recurring"}))
    assert (duration.count, duration.sum) == (1, 0.0)
    assert captured.points("kd.job.last_success.timestamp") == []


async def test_a_job_runs_and_raises_alike_while_metrics_are_off() -> None:
    async with track_job("fx_refresh") as run:
        pass
    assert run.outcome == "ok"
    with pytest.raises(KeyError):
        async with track_job("fx_refresh"):
            raise KeyError("x")


async def test_a_recording_that_breaks_never_breaks_the_job(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken:
        def add(self, *_args: Any) -> None:
            raise RuntimeError("exporter bug")

    with capture_metrics("kd") as captured, monkeypatch.context() as patch:
        assert metrics._live is not None
        patch.setattr(metrics._live, "job_runs", Broken())
        with caplog.at_level(logging.DEBUG, logger="eifi1_server_kit.metrics"):
            async with track_job("fx_refresh") as run:
                pass
    assert run.outcome == "ok"
    assert "_record_job failed" in caplog.text
    assert captured.points("kd.job.last_success.timestamp") == []


class _ScheduledJob:
    def __init__(self, job_id: str, next_run_time: datetime | None) -> None:
        self.id = job_id
        self.next_run_time = next_run_time


class _Scheduler:
    def __init__(self, jobs: list[_ScheduledJob], *, running: bool = True, broken: bool = False) -> None:
        self.running = running
        self._jobs = jobs
        self._broken = broken

    def get_jobs(self) -> list[_ScheduledJob]:
        if self._broken:
            raise RuntimeError("scheduler gone")
        return self._jobs


def test_the_scheduler_gauges_report_it_up_and_each_job_s_next_run() -> None:
    due = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
    with capture_metrics("kd") as captured:
        register_scheduler(_Scheduler([_ScheduledJob("fx_refresh", due), _ScheduledJob("paused", None)]))
        assert _number(captured.points("kd.scheduler.up")).value == 1
        next_runs = captured.points("kd.scheduler.next_run.timestamp")
    assert _number(next_runs).attributes == {"job_name": "fx_refresh"}
    assert _number(next_runs).value == due.timestamp()


def test_a_scheduler_registered_before_setup_is_reported_and_forgotten_at_shutdown() -> None:
    register_scheduler(_Scheduler([]))
    reader = InMemoryMetricReader()
    setup_metrics(MetricsSettings(), namespace="kd", reader=reader)
    assert _number(CapturedMetrics(reader).points("kd.scheduler.up")).value == 1
    shutdown_metrics()
    with capture_metrics("kd") as captured:
        assert _number(captured.points("kd.scheduler.up")).value == 0


def test_without_a_running_scheduler_it_is_down_and_nothing_is_due() -> None:
    with capture_metrics("kd") as captured:
        assert _number(captured.points("kd.scheduler.up")).value == 0
        assert captured.points("kd.scheduler.next_run.timestamp") == []
    with capture_metrics("kd") as captured:
        register_scheduler(_Scheduler([], running=False))
        assert _number(captured.points("kd.scheduler.up")).value == 0


def test_a_gauge_whose_observation_fails_reports_nothing_that_time() -> None:
    with capture_metrics("kd") as captured:
        register_scheduler(_Scheduler([], broken=True))
        assert captured.points("kd.scheduler.next_run.timestamp") == []
        assert _number(captured.points("kd.scheduler.up")).value == 1


# --- an app's own instruments --------------------------------------------------------------

AI_CALLS = Counter("kit_test.ai.calls", description="Model calls by kind and outcome")
QUEUED = UpDownCounter("kit_test.queue.depth", description="Queued notifications")
AI_DURATION = Histogram("kit_test.ai.duration", unit="s", buckets=(0.5, 1.0, 5.0))
ROWS = Histogram("kit_test.import.rows")
PRODUCT = SnapshotGauges(
    {
        "kit_test.users.total": ("", "Registered users, by verified state"),
        "kit_test.fx.age": ("s", "Age of the newest rate"),
    }
)


def test_the_app_s_instruments_record_once_live_and_do_nothing_while_off() -> None:
    AI_CALLS.add(1, {"kind": "invoice"})
    AI_DURATION.record(2.0)
    QUEUED.add(1)
    with capture_metrics("kd") as captured:
        AI_CALLS.add(1, {"kind": "invoice", "outcome": "ok"})
        AI_CALLS.add(2, {"kind": "invoice", "outcome": "ok"})
        QUEUED.add(3)
        QUEUED.add(-1)
        AI_DURATION.record(2.0, {"kind": "invoice"})
        ROWS.record(120)
    assert _number(captured.points("kit_test.ai.calls", {"outcome": "ok"})).value == 3
    assert _number(captured.points("kit_test.queue.depth")).value == 2
    duration = _histogram(captured.points("kit_test.ai.duration"))
    assert tuple(duration.explicit_bounds) == (0.5, 1.0, 5.0)
    assert duration.sum == 2.0
    assert _histogram(captured.points("kit_test.import.rows")).sum == 120
    AI_CALLS.add(1)
    assert _number(captured.points("kit_test.ai.calls", {"outcome": "ok"})).value == 3


def test_an_instrument_declared_while_live_records_at_once() -> None:
    with capture_metrics("kd") as captured:
        late = Counter("kit_test.late.calls")
        late.add(1)
        gauge = Gauge("kit_test.late.gauge", lambda: [({"state": "on"}, 4.0)])
        assert _number(captured.points("kit_test.late.calls")).value == 1
        assert _number(captured.points("kit_test.late.gauge")).attributes == {"state": "on"}
    assert gauge.name == "kit_test.late.gauge"


def test_a_count_with_unit_one_or_a_name_declared_twice_is_refused() -> None:
    with pytest.raises(ValueError, match="never '1'"):
        Counter("kit_test.ratio", unit="1")
    with pytest.raises(ValueError, match="declared twice"):
        Counter("kit_test.ai.calls")


def test_a_recording_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def add(self, *_args: Any) -> None:
            raise TypeError("bad attribute")

    with capture_metrics("kd"), monkeypatch.context() as patch:
        patch.setattr(AI_CALLS, "_instrument", Broken())
        AI_CALLS.add(1, {"kind": "invoice"})


def test_a_snapshot_replaces_the_last_and_drops_what_its_catalogue_lacks(caplog: pytest.LogCaptureFixture) -> None:
    with capture_metrics("kd") as captured:
        PRODUCT.publish({"kit_test.users.total": [({"verified": "true"}, 12.0), ({"verified": "false"}, 3.0)]})
        assert len(captured.points("kit_test.users.total")) == 2
        with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.metrics"):
            PRODUCT.publish({"kit_test.fx.age": [({}, 3600.0)], "kit_test.typo.total": [({}, 1.0)]})
        assert "'kit_test.typo.total' is not in the snapshot's catalogue" in caplog.text
        assert _number(captured.points("kit_test.fx.age")).value == 3600
        assert "kit_test.typo.total" not in captured.names()
    with capture_metrics("kd") as captured:
        assert captured.points("kit_test.fx.age") == [], "shutting down cleared the snapshot"
    assert PRODUCT.names == {"kit_test.users.total", "kit_test.fx.age"}


def test_a_reader_that_collected_nothing_has_no_points() -> None:
    assert CapturedMetrics(InMemoryMetricReader()).names() == frozenset()


# --- the database --------------------------------------------------------------------------


@pytest.fixture
async def engine(tmp_path: Path) -> Any:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}", poolclass=AsyncAdaptedQueuePool)
    yield engine
    await engine.dispose()


async def _statements(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE things (id INTEGER)"))
        await conn.execute(text("INSERT INTO things VALUES (1)"))
        await conn.execute(text("\n  SELECT id\nFROM things"))


async def test_statements_are_timed_by_operation_and_the_pool_is_reported(engine: AsyncEngine) -> None:
    with capture_metrics("kd") as captured:
        instrument_engine(engine)
        instrument_engine(engine)
        await _statements(engine)
        async with engine.connect():
            points = captured.points("kd.db.pool.connections")
    pool = {str(dict(point.attributes or {})["state"]): _number([point]).value for point in points}
    assert pool == {"in_use": 1, "idle": 0, "overflow": 0}, "overflow starts below zero: clamped"
    assert _histogram(captured.points("kd.db.query.duration", {"operation": "select"})).count == 1
    assert _histogram(captured.points("kd.db.query.duration", {"operation": "insert"})).count == 1
    assert _histogram(captured.points("kd.db.query.duration", {"operation": "other"})).count >= 1


def _timers(engine: AsyncEngine) -> int:
    return len(engine.sync_engine.dispatch.before_cursor_execute)


async def test_an_engine_named_before_setup_pays_nothing_until_metrics_go_live(engine: AsyncEngine) -> None:
    """The app's ``Database`` is built in ``create_app``, its metrics set up in the lifespan."""
    instrument_engine(engine)
    await _statements(engine)
    assert _timers(engine) == 0
    reader = InMemoryMetricReader()
    setup_metrics(MetricsSettings(), namespace="kd", reader=reader)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    assert _histogram(CapturedMetrics(reader).points("kd.db.query.duration", {"operation": "select"})).count == 1
    assert _timers(engine) == 1


async def test_with_the_database_switch_off_nothing_is_timed_or_reported(engine: AsyncEngine) -> None:
    with capture_metrics("kd", MetricsSettings(metrics_db_enabled=False)) as captured:
        instrument_engine(engine)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    assert captured.points("kd.db.query.duration") == []
    assert "kd.db.pool.connections" not in captured.names()
    assert _timers(engine) == 0


async def test_a_statement_after_shutdown_or_without_its_start_records_nothing(engine: AsyncEngine) -> None:
    def forget_the_start(conn: Any, *_args: Any) -> None:
        conn.info.clear()

    with capture_metrics("kd") as captured:
        instrument_engine(engine)
        event.listen(engine.sync_engine, "before_cursor_execute", forget_the_start)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        event.remove(engine.sync_engine, "before_cursor_execute", forget_the_start)
    assert captured.points("kd.db.query.duration") == []
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def test_a_pool_without_counts_reports_no_connections() -> None:
    memory = create_async_engine("sqlite+aiosqlite://")
    try:
        with capture_metrics("kd") as captured:
            instrument_engine(memory)
            async with memory.connect() as conn:
                await conn.execute(text(""))
            assert captured.points("kd.db.pool.connections") == []
        assert _histogram(captured.points("kd.db.query.duration", {"operation": "other"})).count == 1
    finally:
        await memory.dispose()
