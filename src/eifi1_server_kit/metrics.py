"""OpenTelemetry metrics, PUSHED over OTLP/HTTP: the request, job and database instruments every
app has, and the hooks for an app's own (0.34, round C of the kit inventory).

keksdose ``backend/keksdose/infrastructure/metrics.py``, its generic part. Why push and not a
``/metrics`` endpoint to scrape: an app runs on Cloud Run, whose instances autoscale, scale to
zero and have no address of their own — there is nothing stable to poll, and polling one of N
instances misses the others. So the SDK exports every ``metrics_export_interval_seconds`` to an
OTLP/HTTP endpoint: the local collector on ``127.0.0.1:4318`` (keksdose's ``dev-obs.sh``; also
a collector sidecar's address on Cloud Run), Grafana Cloud's gateway with a token header, a VPS.

**Off by default, and in tests.** Nothing starts unless ``<APP>_METRICS_ENABLED=true`` and an
exporter is configured: a fresh checkout and the test suite never start an exporter thread or
reach the network. Tests hand :func:`setup_metrics` a reader of their own (an
``InMemoryMetricReader``, or :func:`capture_metrics`). Every recording is a cheap no-op while
metrics are off and NEVER raises: a broken metric must not take down a login or a job.

**What the kit records**, once :func:`setup_metrics` ran with the app's ``namespace``:

* :class:`MetricsMiddleware` — ``http.server.request.duration`` (by method and route),
  ``http.server.requests`` (and status), ``http.server.active_requests``,
  ``http.server.exceptions``. The route is the matched TEMPLATE, read as the request log reads
  it (:func:`~eifi1_server_kit.request_log.route_template`, so a FastAPI 0.15x included router's
  prefix is there), ``unmatched`` when nothing matched; an invented method is ``OTHER``;
* :func:`track_job` — ``<namespace>.job.runs``, ``.job.duration`` and the gauge that matters,
  ``.job.last_success.timestamp``: alert on its AGE, because nothing else notices work that
  stopped; :func:`record_missed_job` — a run the scheduler dropped, ``outcome="missed"`` on the
  same counter; :func:`register_scheduler` — ``.scheduler.up`` and
  ``.scheduler.next_run.timestamp`` for an in-process scheduler (APScheduler on a laptop or a VPS);
* :func:`instrument_engine` — ``<namespace>.db.query.duration`` (by operation) and
  ``.db.pool.connections`` (in use, idle, overflow) on the app's shared engine (the ``sql``
  extra besides).

**An app's own metrics** are declared once, at import, and recorded anywhere:
:class:`Counter`, :class:`UpDownCounter`, :class:`Histogram`, :class:`Gauge` (observed by a
callback) and :class:`SnapshotGauges` (a catalogue a periodic job fills — keksdose's product
gauges). Each is created on the meter when metrics go live and is a no-op until then. The
domain's names and labels stay in the app (keksdose's AI price book, imports, sync, shares).

**Cardinality** (the free tiers are generous, a budget for silliness is not): label with the
route template, never the path; never with a user, an address, a tenant or an invoice; every
label's values a small, enumerable set. **Two naming traps**, each a metric nobody can query:
a count's unit is ``""``, never ``"1"`` (Prometheus appends ``_ratio`` to a unit-"1" gauge; the
instruments refuse it), and no label is named ``job`` or ``instance`` — Prometheus's target
labels, derived from the resource, win the collision (hence ``job_name``).

**On Cloud Run with CPU throttling** the exporter's thread has CPU only while a request is in
flight, so a request-serving service's series arrive in bursts: gaps, not zeros, on a quiet
service. A one-shot Cloud Run Job exits long before the first periodic export, so it runs
inside :func:`one_shot_metrics`, which flushes on the way out under a STABLE instance id.

The ``otel`` extra (``eifi1-server-kit[otel]``): the SDK and its OTLP/HTTP exporter.
"""

from __future__ import annotations

import abc
import contextlib
import logging
import os
import re
import socket
import time
import weakref
from collections.abc import AsyncGenerator, Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, SecretStr

try:
    from opentelemetry.metrics import CallbackOptions, Meter, Observation
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import (
        ConsoleMetricExporter,
        DataPointT,
        InMemoryMetricReader,
        MetricReader,
        PeriodicExportingMetricReader,
    )
    from opentelemetry.sdk.resources import Resource
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.metrics needs OpenTelemetry: install the kit with its otel extra, eifi1-server-kit[otel]."
    ) from exc
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from eifi1_server_kit.request_log import UNMATCHED, method_label, route_template

if TYPE_CHECKING:
    from opentelemetry.metrics import Counter as OtelCounter
    from opentelemetry.metrics import Histogram as OtelHistogram
    from opentelemetry.metrics import UpDownCounter as OtelUpDownCounter
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine

__all__ = [
    "CLIENT_CLOSED_REQUEST",
    "DB_BUCKETS",
    "HTTP_BUCKETS",
    "JOB_BUCKETS",
    "Attributes",
    "CapturedMetrics",
    "Counter",
    "Gauge",
    "Histogram",
    "MetricsMiddleware",
    "MetricsSettings",
    "Sample",
    "ScheduledJobLike",
    "SchedulerLike",
    "SnapshotGauges",
    "TrackedJob",
    "UpDownCounter",
    "capture_metrics",
    "flush_metrics",
    "instrument_engine",
    "metrics_enabled",
    "one_shot_metrics",
    "parse_otlp_headers",
    "record_missed_job",
    "register_scheduler",
    "setup_metrics",
    "shutdown_metrics",
    "track_job",
]

logger = logging.getLogger("eifi1_server_kit.metrics")

#: A recording's labels: a small, enumerable set of values each.
type Attributes = Mapping[str, str | bool | int | float]
#: An observed value: the labels it is broken down by, and the number (keksdose's ``Sample``).
type Sample = tuple[Mapping[str, str], float]

# Histogram buckets, in seconds; explicit, because the SDK's default puts nearly every API
# request in one bucket. The HTTP set is COARSE on purpose: a histogram costs (boundaries + 3)
# series per label set, and keksdose's ~148 routes × methods would pay every extra boundary
# 148 times per instance. Six keep an app inside a 10k-series budget and still resolve p95
# between 100 ms and 1 s.
#: ``http.server.request.duration``'s boundaries.
HTTP_BUCKETS = (0.01, 0.05, 0.1, 0.5, 1.0, 5.0)
#: ``<namespace>.job.duration``'s boundaries: a sweep of seconds to a quarter-hour batch.
JOB_BUCKETS = (0.1, 0.5, 1.0, 5.0, 15.0, 60.0, 300.0, 900.0)
#: ``<namespace>.db.query.duration``'s boundaries.
DB_BUCKETS = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1.0, 5.0)

#: The status of a request whose client went away before it was answered (nginx's): a person
#: closing a tab is not a server error and must never page anyone.
CLIENT_CLOSED_REQUEST = 499

_NAMESPACE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_QUERY_STARTED = "eifi1_server_kit.metrics.query_started"
_SQL_OPERATIONS = frozenset({"select", "insert", "update", "delete"})
#: (label, pool method, clamped at zero): QueuePool's ``overflow()`` starts at ``-pool_size``
#: and counts up, so an idle app would report "-1 connections" beyond the pool.
_POOL_STATES = (("in_use", "checkedout", False), ("idle", "checkedin", False), ("overflow", "overflow", True))


class MetricsSettings(BaseModel):
    """The metrics' settings, for the app's settings to INHERIT, so each reads its own variables
    (``KEKSDOSE_METRICS_ENABLED``, ``STAUNLABOR_METRICS_OTLP_ENDPOINT``) — keksdose's names::

        class Settings(BaseSettings, DatabaseSettings, MetricsSettings):
            model_config = SettingsConfigDict(env_prefix="KEKSDOSE_")
    """

    model_config = ConfigDict(from_attributes=True)

    #: The switch. Off: a checkout and the tests never start an exporter thread.
    metrics_enabled: bool = False
    #: The OTLP/HTTP endpoint, its whole URL with ``/v1/metrics``. The default is the local
    #: collector (and a Cloud Run collector sidecar); blank exports over OTLP to nowhere.
    metrics_otlp_endpoint: str = "http://127.0.0.1:4318/v1/metrics"
    #: Headers sent with every export, ``"k=v,k2=v2"``, each value percent-decoded
    #: (:func:`parse_otlp_headers`): Grafana Cloud's ``Authorization=Basic%20…``. Secret
    #: Manager in production; never in a ``repr``.
    metrics_otlp_headers: SecretStr = Field(default=SecretStr(""), repr=False)
    #: How often the exporter pushes, in seconds.
    metrics_export_interval_seconds: int = Field(default=30, ge=1, le=3600)
    #: Also print every export on standard output: a look without a collector.
    metrics_console_export: bool = False
    #: The ``service.name``; blank is the caller's (``<namespace>-api``, a job's
    #: ``<namespace>-jobs``) — set, it wins over both, a deploy's escape hatch.
    metrics_service_name: str = ""
    #: The ``deployment.environment`` resource attribute: ``dev`` or ``prod``.
    metrics_environment: str = "dev"
    #: The query timing and the pool gauges of :func:`instrument_engine`.
    metrics_db_enabled: bool = True


def parse_otlp_headers(raw: str) -> dict[str, str]:
    """``"a=b,c=d"`` → ``{"a": "b", "c": "d"}`` (keksdose's): a value may hold ``=`` (base64's
    padding) and is PERCENT-DECODED, as the OTel spec defines ``OTEL_EXPORTER_OTLP_HEADERS`` and
    every vendor's snippet writes it — Grafana Cloud's ``Authorization=Basic%20<base64>`` sent
    literally is a 401 that looks exactly like a bad token. A pair without ``=`` is skipped."""
    headers: dict[str, str] = {}
    for pair in raw.split(","):
        key, sep, value = pair.strip().partition("=")
        if sep and key.strip():
            headers[key.strip()] = unquote(value.strip())
    return headers


# --- the live state ----------------------------------------------------------------------


@dataclass(slots=True)
class _Live:
    provider: MeterProvider
    namespace: str
    db_enabled: bool
    http_duration: OtelHistogram
    http_requests: OtelCounter
    http_active: OtelUpDownCounter
    http_exceptions: OtelCounter
    job_runs: OtelCounter
    job_duration: OtelHistogram
    db_query_duration: OtelHistogram
    # Read by the gauges' callbacks on the exporter's thread, written on the app's: a torn read
    # costs one stale sample, never a crash — cheaper than a lock on every request.
    job_last_success: dict[str, float] = field(default_factory=dict)


_live: _Live | None = None
_declared: dict[str, _Declared] = {}
_snapshots: list[SnapshotGauges] = []
# What the app named, whether or not metrics are live yet (its `Database` is built in
# `create_app`, its scheduler started in the lifespan, metrics set up there too): read by the
# gauges, timed once live, forgotten at shutdown.
_scheduler: SchedulerLike | None = None
_engine: Engine | None = None
#: Engines whose statements are timed already: listeners stay for the engine's life, so a second
#: setup (a test's) must not add a second pair.
_timed_engines: weakref.WeakSet[Engine] = weakref.WeakSet()


def _never_raises[**P](fn: Callable[P, None]) -> Callable[P, None]:
    """A metric's bug never surfaces in the feature it measures: logged at DEBUG, swallowed."""

    def guarded(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            fn(*args, **kwargs)
        except Exception:
            logger.debug("metrics: %s failed", getattr(fn, "__qualname__", "a recording"), exc_info=True)

    return guarded


def _observations(observe: Callable[[], Iterable[Sample]], name: str) -> Callable[[CallbackOptions], list[Observation]]:
    def callback(_options: CallbackOptions) -> list[Observation]:
        try:
            return [Observation(value, dict(labels)) for labels, value in observe()]
        except Exception:
            logger.debug("metrics: the gauge %s failed to observe", name, exc_info=True)
            return []

    return callback


def _readers(settings: MetricsSettings) -> list[MetricReader]:
    interval = settings.metrics_export_interval_seconds * 1000
    readers: list[MetricReader] = []
    if settings.metrics_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        headers = parse_otlp_headers(settings.metrics_otlp_headers.get_secret_value())
        exporter = OTLPMetricExporter(endpoint=settings.metrics_otlp_endpoint, headers=headers or None)
        readers.append(PeriodicExportingMetricReader(exporter, export_interval_millis=interval))
    if settings.metrics_console_export:
        readers.append(PeriodicExportingMetricReader(ConsoleMetricExporter(), export_interval_millis=interval))
    return readers


def setup_metrics(
    settings: MetricsSettings,
    *,
    namespace: str,
    service_name: str | None = None,
    instance_id: str | None = None,
    reader: MetricReader | None = None,
) -> bool:
    """Install the meter provider; ``True`` when metrics are live. Idempotent: a second call
    while live changes nothing. In the app's lifespan, before the first request records::

        setup_metrics(settings, namespace="keksdose")

    ``namespace`` (lower case, ``[a-z][a-z0-9_]*``) is ``service.namespace`` and the prefix of
    the kit's job and database instruments, so keksdose's ``keksdose.job.runs`` keeps its name.
    ``service.name`` is ``settings.metrics_service_name``, else ``service_name``, else
    ``<namespace>-api``. ``instance_id`` is ``service.instance.id``, ``<hostname>-<pid>`` by
    default: up to N instances push the same series, and without distinct ids the backend
    rejects their samples as duplicates. ``reader`` replaces the configured exporters — a
    test's in-memory reader, live whatever the switch says.

    Off (``False``) when the switch is off, and with a warning when it is on and no exporter
    is configured. A :class:`ValueError` for a namespace outside the pattern."""
    global _live
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError(f"a metrics namespace matches {_NAMESPACE.pattern}: {namespace!r}")
    if _live is not None:
        return True
    if reader is None and not settings.metrics_enabled:
        return False
    readers = [reader] if reader is not None else _readers(settings)
    if not readers:
        logger.warning("metrics are enabled but no exporter is configured: nothing is recorded")
        return False
    name = settings.metrics_service_name or service_name or f"{namespace}-api"
    resource = Resource.create(
        {
            "service.name": name,
            "service.namespace": namespace,
            "service.instance.id": instance_id or f"{socket.gethostname()}-{os.getpid()}",
            "deployment.environment": settings.metrics_environment,
        }
    )
    # NOT OpenTelemetry's global provider (keksdose set it): FastAPI 0.15x records its own
    # `http.server.request.duration` and `http.server.active_requests` through the global one
    # once it is configured — the same names in other buckets and units, every request counted
    # twice. The kit records through this handle only.
    provider = MeterProvider(resource=resource, metric_readers=readers)
    meter = provider.get_meter(namespace)
    live = _Live(
        provider=provider,
        namespace=namespace,
        db_enabled=settings.metrics_db_enabled,
        # Latency is not split by status: that multiplies the histogram's series by every status
        # a route answers, for a percentile nobody reads. The status is on the cheap counter.
        http_duration=meter.create_histogram(
            "http.server.request.duration",
            unit="s",
            description="Duration of HTTP requests, by route and method",
            explicit_bucket_boundaries_advisory=HTTP_BUCKETS,
        ),
        http_requests=meter.create_counter(
            "http.server.requests", unit="", description="HTTP requests by route, method and status code"
        ),
        http_active=meter.create_up_down_counter(
            "http.server.active_requests", unit="", description="In-flight HTTP requests"
        ),
        http_exceptions=meter.create_counter(
            "http.server.exceptions", unit="", description="Requests that left an unhandled exception"
        ),
        job_runs=meter.create_counter(f"{namespace}.job.runs", unit="", description="Job runs by outcome"),
        job_duration=meter.create_histogram(
            f"{namespace}.job.duration",
            unit="s",
            description="Job wall-clock duration",
            explicit_bucket_boundaries_advisory=JOB_BUCKETS,
        ),
        db_query_duration=meter.create_histogram(
            f"{namespace}.db.query.duration",
            unit="s",
            description="SQL statement duration by operation",
            explicit_bucket_boundaries_advisory=DB_BUCKETS,
        ),
    )
    meter.create_observable_gauge(
        f"{namespace}.job.last_success.timestamp",
        callbacks=[_observations(lambda: _job_last_success(live), "job.last_success")],
        unit="s",
        description="Unix time of a job's last successful run: alert on its age",
    )
    meter.create_observable_gauge(
        f"{namespace}.scheduler.up",
        callbacks=[_observations(_scheduler_up, "scheduler.up")],
        unit="",
        description="1 while the in-process scheduler runs on this instance",
    )
    meter.create_observable_gauge(
        f"{namespace}.scheduler.next_run.timestamp",
        callbacks=[_observations(_scheduler_next_runs, "scheduler.next_run")],
        unit="s",
        description="Unix time each job is next due: the scheduler still schedules",
    )
    if live.db_enabled:
        meter.create_observable_gauge(
            f"{namespace}.db.pool.connections",
            callbacks=[_observations(_pool_connections, "db.pool")],
            unit="",
            description="SQLAlchemy pool connections by state",
        )
    for declared in _declared.values():
        declared._bind(meter)
    _live = live
    _time_engine(live)
    logger.info(
        "metrics enabled: service=%s endpoint=%s interval=%ss",
        name,
        "(a reader of its own)" if reader is not None else settings.metrics_otlp_endpoint or "(none)",
        settings.metrics_export_interval_seconds,
    )
    return True


def metrics_enabled() -> bool:
    """Whether metrics are live in this process (a job that only feeds the exporter asks)."""
    return _live is not None


def flush_metrics(timeout_millis: int = 10_000) -> None:
    """Export now; a no-op while off, and never raises."""
    if _live is not None:
        try:
            _live.provider.force_flush(timeout_millis=timeout_millis)
        except Exception:
            logger.debug("metrics: the flush failed", exc_info=True)


def shutdown_metrics() -> None:
    """Export a last time and tear down; safe while off, never raises. The final export blocks,
    so the app's lifespan runs it in a thread — Cloud Run allows ~10 s after SIGTERM, and a slow
    gateway must not hold the event loop: ``await asyncio.to_thread(shutdown_metrics)``."""
    global _live, _scheduler, _engine
    live, _live, _scheduler, _engine = _live, None, None, None
    for declared in _declared.values():
        declared._unbind()
    for snapshot in _snapshots:
        snapshot.clear()
    if live is not None:
        try:
            live.provider.shutdown()
        except Exception:
            logger.debug("metrics: the provider's shutdown failed", exc_info=True)


@contextlib.contextmanager
def one_shot_metrics(settings: MetricsSettings, *, namespace: str, job: str) -> Generator[bool]:
    """Metrics for a process that runs one job and exits (a Cloud Run Job, keksdose's
    ``python -m keksdose.jobs <name>``); yields whether they are live::

        with one_shot_metrics(settings, namespace="keksdose", job=args.name):
            asyncio.run(run(args.name))

    ``service.name`` ``<namespace>-jobs`` (the settings' own still wins) and a STABLE
    ``service.instance.id``, ``job:<job>``: a fresh one per run would mint a new series every run.
    On the way out — raised or not — the last export, which is the point: the run is over long
    before the periodic export fires, and without it the run's metrics, "the job failed"
    included, die with the process. A counter of such a job reads ``1 … 1 … 1``: query it with
    ``max_over_time``, never ``increase``."""
    live = setup_metrics(settings, namespace=namespace, service_name=f"{namespace}-jobs", instance_id=f"job:{job}")
    try:
        yield live
    finally:
        shutdown_metrics()


# --- an app's own instruments ------------------------------------------------------------


class _Declared(abc.ABC):
    """An instrument declared at import, created on the meter while metrics are live."""

    __slots__ = ("description", "name", "unit")

    def __init__(self, name: str, unit: str, description: str) -> None:
        if unit == "1":
            raise ValueError(f"{name}: a count's unit is '', never '1' (Prometheus would add _ratio)")
        if name in _declared:
            raise ValueError(f"the metric {name!r} is declared twice")
        self.name, self.unit, self.description = name, unit, description
        _declared[name] = self
        if _live is not None:
            self._bind(_live.provider.get_meter(_live.namespace))

    @abc.abstractmethod
    def _bind(self, meter: Meter) -> None:
        """Create the instrument on ``meter``."""
        ...

    @abc.abstractmethod
    def _unbind(self) -> None:
        """Drop the instrument: its provider is shut down."""
        ...


class Counter(_Declared):
    """A monotonic count, declared once in the app's metrics module::

        AI_CALLS = Counter("keksdose.ai.calls", description="Model calls by kind and outcome")
        AI_CALLS.add(1, {"kind": "invoice", "outcome": "ok"})

    The name is the app's whole name (keksdose's dashboards keep theirs); declared twice, or
    with the unit ``"1"``, a :class:`ValueError`. :meth:`add` is a no-op while metrics are off
    and never raises."""

    __slots__ = ("_instrument",)

    def __init__(self, name: str, *, unit: str = "", description: str = "") -> None:
        self._instrument: OtelCounter | None = None
        super().__init__(name, unit, description)

    def _bind(self, meter: Meter) -> None:
        self._instrument = meter.create_counter(self.name, unit=self.unit, description=self.description)

    def _unbind(self) -> None:
        self._instrument = None

    @_never_raises
    def add(self, amount: float, attributes: Attributes | None = None) -> None:
        """Count ``amount`` (zero or more) under ``attributes``."""
        if self._instrument is not None:
            self._instrument.add(amount, attributes)


class UpDownCounter(_Declared):
    """A count that goes down too (in flight, queued); :meth:`add` takes a negative amount.
    Otherwise as :class:`Counter`."""

    __slots__ = ("_instrument",)

    def __init__(self, name: str, *, unit: str = "", description: str = "") -> None:
        self._instrument: OtelUpDownCounter | None = None
        super().__init__(name, unit, description)

    def _bind(self, meter: Meter) -> None:
        self._instrument = meter.create_up_down_counter(self.name, unit=self.unit, description=self.description)

    def _unbind(self) -> None:
        self._instrument = None

    @_never_raises
    def add(self, amount: float, attributes: Attributes | None = None) -> None:
        """Add ``amount``, negative to take away, under ``attributes``."""
        if self._instrument is not None:
            self._instrument.add(amount, attributes)


class Histogram(_Declared):
    """A distribution — a duration in seconds, a size — with explicit ``buckets``, since the
    SDK's default puts most values in one::

        AI_DURATION = Histogram("keksdose.ai.duration", unit="s", buckets=(0.5, 1, 2, 5, 10, 30, 60))

    Each boundary costs a series per label set: few boundaries, few labels. Otherwise as
    :class:`Counter`."""

    __slots__ = ("_instrument", "buckets")

    def __init__(
        self, name: str, *, unit: str = "", description: str = "", buckets: Sequence[float] | None = None
    ) -> None:
        self.buckets = tuple(buckets) if buckets is not None else None
        self._instrument: OtelHistogram | None = None
        super().__init__(name, unit, description)

    def _bind(self, meter: Meter) -> None:
        self._instrument = meter.create_histogram(
            self.name, unit=self.unit, description=self.description, explicit_bucket_boundaries_advisory=self.buckets
        )

    def _unbind(self) -> None:
        self._instrument = None

    @_never_raises
    def record(self, value: float, attributes: Attributes | None = None) -> None:
        """Record ``value`` under ``attributes``."""
        if self._instrument is not None:
            self._instrument.record(value, attributes)


class Gauge(_Declared):
    """A value read when the exporter collects — on its thread — by ``observe``, which answers
    :data:`Sample` s, ``(labels, value)``; one that raises reports nothing that time::

        QUEUE = Gauge("keksdose.notifications.queued", lambda: [({}, float(len(queue)))])
    """

    __slots__ = ("_observe",)

    def __init__(
        self, name: str, observe: Callable[[], Iterable[Sample]], *, unit: str = "", description: str = ""
    ) -> None:
        self._observe = observe
        super().__init__(name, unit, description)

    def _bind(self, meter: Meter) -> None:
        meter.create_observable_gauge(
            self.name, callbacks=[_observations(self._observe, self.name)], unit=self.unit, description=self.description
        )

    def _unbind(self) -> None:
        """Nothing to drop: the callback goes with its provider."""


class SnapshotGauges:
    """Gauges a periodic job fills from one query (keksdose's product gauges: users, budgets, the
    feedback backlog), declared as a catalogue of ``name: (unit, description)``::

        PRODUCT = SnapshotGauges({"keksdose.users.total": ("", "Registered users (excl. demo)")})
        PRODUCT.publish({"keksdose.users.total": [({"verified": "true"}, 12.0)]})

    :meth:`publish` REPLACES what every gauge reports in one swap — the exporter's thread sees
    the old snapshot or the new one, never an empty one between. A name outside the catalogue
    is dropped with a warning: a typo must not become a blank panel unnoticed. Cleared when
    metrics shut down."""

    __slots__ = ("_snapshot", "names")

    def __init__(self, catalogue: Mapping[str, tuple[str, str]]) -> None:
        self.names = frozenset(catalogue)
        self._snapshot: Mapping[str, Sequence[Sample]] = {}
        for name, (unit, description) in catalogue.items():
            Gauge(name, self._reader(name), unit=unit, description=description)
        _snapshots.append(self)

    def _reader(self, name: str) -> Callable[[], Sequence[Sample]]:
        return lambda: self._snapshot.get(name, ())

    def publish(self, snapshot: Mapping[str, Sequence[Sample]]) -> None:
        """Report ``snapshot`` from now on, in place of the last one."""
        for name in snapshot.keys() - self.names:
            logger.warning("metrics: %r is not in the snapshot's catalogue, dropped", name)
        self._snapshot = {name: samples for name, samples in snapshot.items() if name in self.names}

    def clear(self) -> None:
        """Report nothing until the next :meth:`publish`."""
        self._snapshot = {}


# --- HTTP --------------------------------------------------------------------------------


class MetricsMiddleware:
    """The HTTP instruments, as a pure ASGI middleware (not ``BaseHTTPMiddleware``: one wrapper,
    no task group)::

        app.add_middleware(MetricsMiddleware)  # last: the outermost, so it times everything

    Labels by the matched route's TEMPLATE (:func:`~eifi1_server_kit.request_log.route_template`),
    which the router sets downstream — ``unmatched`` when none matched, or a scanner's every URL
    would be a series — and the method, ``OTHER`` for one no route can have. The status: the
    one answered, 500 when the app raised before answering, :data:`CLIENT_CLOSED_REQUEST` when
    the client went away first (a cancel after the answer started keeps its real status). It
    reads whether metrics are live per request, so it is added while the app is built and the
    lifespan sets metrics up later."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        live = _live
        if scope["type"] != "http" or live is None:
            await self.app(scope, receive, send)
            return
        method = method_label(scope.get("method", ""))
        status = 500
        responded = False

        async def noting_send(message: Message) -> None:
            nonlocal status, responded
            if message["type"] == "http.response.start":
                status, responded = message["status"], True
            await send(message)

        in_flight = {"http.request.method": method}
        live.http_active.add(1, in_flight)
        started = time.perf_counter()
        try:
            await self.app(scope, receive, noting_send)
        except Exception as exc:
            live.http_exceptions.add(1, {"exception.type": type(exc).__name__})
            raise
        except BaseException:
            # A cancel (the client hung up, the server stops) is no Exception: without this it
            # would count as the 500 it never was.
            if not responded:
                status = CLIENT_CLOSED_REQUEST
            raise
        finally:
            elapsed = time.perf_counter() - started
            live.http_active.add(-1, in_flight)
            labels = {"http.request.method": method, "http.route": route_template(scope) or UNMATCHED}
            live.http_duration.record(elapsed, labels)
            live.http_requests.add(1, {**labels, "http.response.status_code": status})


# --- jobs --------------------------------------------------------------------------------


@dataclass(slots=True)
class TrackedJob:
    """One run :func:`track_job` measured, filled in when it ends: for the app's durable receipt
    (keksdose's ``job_runs``), written after the ``async with``."""

    name: str
    #: ``ok``, ``error``, or ``None`` while it runs — and after a cancel, which is not counted
    #: (``missed`` is :func:`record_missed_job`'s, for a run that never started).
    outcome: str | None = None
    #: Its wall-clock time, in seconds.
    seconds: float = 0.0
    #: What it raised.
    error: Exception | None = None


@contextlib.asynccontextmanager
async def track_job(name: str) -> AsyncGenerator[TrackedJob]:
    """Measure one run of the job ``name``: ``<namespace>.job.runs`` by outcome,
    ``.job.duration``, and on success ``.job.last_success.timestamp``::

        async with track_job("fx_refresh"):
            await refresh_rates()

    What the job raises is raised. The label is ``job_name``, never ``job`` (the module's
    traps); the name is the app's constant, never a run's id. Inert while metrics are off."""
    run = TrackedJob(name)
    started = time.perf_counter()
    try:
        yield run
    except Exception as exc:
        run.outcome, run.seconds, run.error = "error", time.perf_counter() - started, exc
        _record_job(run)
        raise
    run.outcome, run.seconds = "ok", time.perf_counter() - started
    _record_job(run)


def record_missed_job(name: str) -> None:
    """A run of the job ``name`` the in-process scheduler dropped, counted on
    ``<namespace>.job.runs`` as ``outcome="missed"`` beside the ``ok`` and ``error`` runs
    (keksdose's ``scheduler._on_job_missed``, 0.35) — APScheduler's ``EVENT_JOB_MISSED``, a run
    time that passed beyond its grace while the process was busy or asleep::

        def on_job_missed(event: JobExecutionEvent) -> None:
            logger.warning("scheduled job %s missed its run time", event.job_id)
            record_missed_job(event.job_id)

        scheduler.add_listener(on_job_missed, EVENT_JOB_MISSED)

    Without it a misfire's one trace is APScheduler's warning in the log, and a dashboard cannot
    tell "ran and did nothing" from "did not run". :func:`track_job` measures a run that happened;
    this one never started, so its ``.job.duration`` is 0 s (the histogram's count stays the
    counter's, as keksdose's dashboards read it) and the last success is left alone. Inert while
    metrics are off, and never raises."""
    _record_job(TrackedJob(name, outcome="missed"))


@_never_raises
def _record_job(run: TrackedJob) -> None:
    live = _live
    if live is None:
        return
    live.job_runs.add(1, {"job_name": run.name, "outcome": str(run.outcome)})
    live.job_duration.record(run.seconds, {"job_name": run.name})
    if run.outcome == "ok":
        live.job_last_success[run.name] = time.time()


class ScheduledJobLike(Protocol):
    """A scheduled job as :func:`register_scheduler` reads it (APScheduler's ``Job``)."""

    @property
    def id(self) -> str: ...

    @property
    def next_run_time(self) -> datetime | None: ...


class SchedulerLike(Protocol):
    """An in-process scheduler as :func:`register_scheduler` reads it (APScheduler's)."""

    @property
    def running(self) -> bool: ...

    def get_jobs(self) -> Sequence[ScheduledJobLike]: ...


def register_scheduler(scheduler: SchedulerLike | None) -> None:
    """Hand the in-process scheduler, once started, to ``.scheduler.up`` and
    ``.scheduler.next_run.timestamp``; ``None`` when it stops. Without one the first reports 0.
    Before or after :func:`setup_metrics` alike; forgotten when metrics shut down."""
    global _scheduler
    _scheduler = scheduler


def _job_last_success(live: _Live) -> list[Sample]:
    return [({"job_name": name}, at) for name, at in list(live.job_last_success.items())]


def _scheduler_up() -> list[Sample]:
    scheduler = _scheduler
    return [({}, 1.0 if scheduler is not None and scheduler.running else 0.0)]


def _scheduler_next_runs() -> list[Sample]:
    scheduler = _scheduler
    if scheduler is None:
        return []
    return [
        ({"job_name": job.id}, job.next_run_time.timestamp())
        for job in scheduler.get_jobs()
        if job.next_run_time is not None
    ]


# --- the database ------------------------------------------------------------------------


def instrument_engine(engine: AsyncEngine | Engine) -> None:
    """Time every statement on the app's SHARED engine and report its pool (the ``sql`` extra)::

        app.state.database = Database(settings, hide_parameters=deployed)
        instrument_engine(app.state.database.engine)

    Before or after :func:`setup_metrics` alike — the engine is timed once metrics go live —
    and while they are off (or ``metrics_db_enabled`` is) nothing is attached: a run without
    metrics pays not even a clock read per statement. Never a job's throw-away engine: its pool
    would be reported after it was disposed. The engine named last is the one reported; one is
    timed once, however often it is named; forgotten when metrics shut down."""
    global _engine
    _engine = cast("Engine", getattr(engine, "sync_engine", engine))
    if _live is not None:
        _time_engine(_live)


def _time_engine(live: _Live) -> None:
    sync_engine = _engine
    if sync_engine is None or not live.db_enabled or sync_engine in _timed_engines:
        return
    _timed_engines.add(sync_engine)

    from sqlalchemy import event

    def started(conn: Any, _cursor: Any, _statement: Any, _parameters: Any, _context: Any, _many: Any) -> None:
        conn.info[_QUERY_STARTED] = time.perf_counter()

    def finished(conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _many: Any) -> None:
        began = conn.info.pop(_QUERY_STARTED, None)
        if began is not None:
            _record_query(statement, time.perf_counter() - began)

    event.listen(sync_engine, "before_cursor_execute", started)
    event.listen(sync_engine, "after_cursor_execute", finished)


@_never_raises
def _record_query(statement: str, seconds: float) -> None:
    live = _live
    if live is None:
        return
    head = statement.split(None, 1)[0].lower() if statement.strip() else ""
    live.db_query_duration.record(seconds, {"operation": head if head in _SQL_OPERATIONS else "other"})


def _pool_connections() -> list[Sample]:
    pool = getattr(_engine, "pool", None)
    samples: list[Sample] = []
    for state, method, clamped in _POOL_STATES:
        count = getattr(pool, method, None)
        if callable(count):
            value = float(count())
            samples.append(({"state": state}, max(value, 0.0) if clamped else value))
    return samples


# --- the app's tests ---------------------------------------------------------------------


class CapturedMetrics:
    """What :func:`capture_metrics` recorded, read from its in-memory reader."""

    def __init__(self, reader: InMemoryMetricReader) -> None:
        self.reader = reader

    def _metrics(self) -> dict[str, list[DataPointT]]:
        out: dict[str, list[DataPointT]] = {}
        data = self.reader.get_metrics_data()
        for resource_metrics in data.resource_metrics if data is not None else ():
            for scope_metrics in resource_metrics.scope_metrics:
                for metric in scope_metrics.metrics:
                    out.setdefault(metric.name, []).extend(metric.data.data_points)
        return out

    def names(self) -> frozenset[str]:
        """Every metric with a point so far."""
        return frozenset(self._metrics())

    def points(self, name: str, attributes: Mapping[str, object] | None = None) -> list[DataPointT]:
        """``name``'s points whose labels include ``attributes``; a counter's or a gauge's has a
        ``value``, a histogram's a ``count`` and a ``sum``."""
        wanted = dict(attributes or {})
        return [
            point
            for point in self._metrics().get(name, [])
            if all((point.attributes or {}).get(key) == value for key, value in wanted.items())
        ]


@contextlib.contextmanager
def capture_metrics(namespace: str = "app", settings: MetricsSettings | None = None) -> Generator[CapturedMetrics]:
    """Metrics live for a test, into memory — no exporter thread, no network — and off again
    after; whatever was live before is shut down first, or it would win::

        with capture_metrics("keksdose") as captured:
            await client.get("/api/v1/budgets")
        assert captured.points("http.server.requests", {"http.route": "/api/v1/budgets"})
    """
    shutdown_metrics()
    reader = InMemoryMetricReader()
    setup_metrics(settings or MetricsSettings(), namespace=namespace, reader=reader)
    try:
        yield CapturedMetrics(reader)
    finally:
        shutdown_metrics()
