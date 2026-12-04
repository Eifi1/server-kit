"""One line per API request, with nothing of the visitor in it: the request log.

Round A of the kit inventory (A10): Staunlabor ``staunlabor/request_log.py`` (pure ASGI, one
JSON line per ``/api`` call for Cloud Logging's log-based metrics: the route's template, the
status, the time, the CPU share, a cold start, a budget refusal), keksdose
``infrastructure/request_logger.py`` (the query and a write's body, opt-in, with every secret
and every typed text redacted; bodies some routes never print) and kastlan ``main.py``
(``RequestLoggingMiddleware``, plain text) — three loggers of the same requests.

**Nothing of the visitor**: the line holds the matched route's TEMPLATE
(``/api/v1/feedback/{feedback_id}``), never the path as sent — a path can carry an id, a
place or a token (keksdose's map tiles and unsubscribe link) — and an unmatched request is
``unmatched``, its path being the sender's own text. No address, no header, no identifier;
the per-address budget's key is the limiter's, never read here. The query and a write's body
are off by default; switched on, they are keksdose's redacted forms. An app whose privacy policy
names more (keksdose's own line, 0.35) switches it on: the path as sent, its content segments
still printed as their template, and the caller's address — each an option, off by default.

Pure ASGI, not Starlette's ``BaseHTTPMiddleware``: that one runs the app in a task of its own,
where a fresh asyncpg connection loses SQLAlchemy's greenlet context (kastlan's
MissingGreenlet), and it must read a body the route reads again. Here a write's body is read
as the route reads it — a tee on ``receive`` — so nothing is held for the log that the route
did not ask for, and the route gets every byte unchanged. Layer 1: Starlette's types only.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Literal, TextIO

from starlette.types import ASGIApp, Message, Receive, Scope, Send

__all__ = [
    "CLIENT_CLOSED_REQUEST",
    "EVENT",
    "FREE_TEXT_QUERY_KEYS",
    "SECRET_KEYS",
    "UNMATCHED",
    "CpuShares",
    "RequestLogLine",
    "RequestLogMiddleware",
    "Switch",
    "access_message",
    "json_lines",
    "log_lines",
    "method_label",
    "redact_body",
    "redact_query",
    "route_template",
]

#: What the log-based metrics select the lines by (Staunlabor's ``create-log-metrics.sh``).
EVENT = "api_request"
#: The route of a request no route matched: its path is the sender's own text, never written.
UNMATCHED = "unmatched"
#: The status of a request whose client went away before it was answered (nginx's): a person
#: closing a tab is not a server error and must never page anyone. The request log's and
#: :class:`~eifi1_server_kit.metrics.MetricsMiddleware`'s, which re-exports it.
CLIENT_CLOSED_REQUEST = 499
#: One request's line, as the writer gets it.
type RequestLogLine = dict[str, object]
#: An on/off option read on EVERY request: a bool, or a function the middleware asks each time
#: (keksdose's ``lambda: get_settings().request_log_body``, which a test turns on and off with
#: the settings' cache cleared, and an operator with an environment variable).
type Switch = bool | Callable[[], bool]

#: The methods a route can have; any other a client invents is ``OTHER``.
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
#: The methods whose body may be logged.
_WRITES = frozenset({"POST", "PUT", "PATCH"})

#: Keys whose values are a credential or what a person typed, replaced by ``***`` wherever
#: they appear in a query or a body (keksdose's list): passwords, the second factor's code or
#: secret, every token, a Web Push subscription's ``auth`` (and the ``old_auth`` its
#: replacement proves itself with), and ``query`` — a typed search or address is a person's
#: home more often than not. :func:`redact_query` and :func:`redact_body` also treat every key
#: ending in ``token``, starting with ``wrapped`` (a key wrapped under one derived from the
#: password) or holding ``password`` or ``secret`` as one: a list is always one schema behind.
SECRET_KEYS = frozenset(
    {
        "password",
        "current_password",
        "new_password",
        "totp_code",
        "totp_secret",
        "code",
        "otp",
        "secret",
        "token",
        "query",
        "auth",
        "old_auth",
    }
)
#: Query parameters that carry what a person TYPED, and so are content rather than structure:
#: the free-text search (``?q=``, keksdose's register and the admin's user search). Body fields
#: are not listed: a write's body is what its log line exists to debug. An app adds its own
#: (keksdose's ``payee`` and ``memo`` filters): ``FREE_TEXT_QUERY_KEYS | {"payee", "memo"}``.
FREE_TEXT_QUERY_KEYS = frozenset({"q", "search"})

#: The longest body excerpt written, in characters, and the largest JSON body read for one.
_MAX_BODY = 1000
_MAX_READ = 1024 * 1024
_SECRET_SUBSTRINGS = ("password", "secret")


def method_label(method: str) -> str:
    """A request's method as a label: one a route can have, else ``OTHER`` — the parser takes
    every verb a WebDAV scanner invents, and a passed-through label would be bounded by nothing.
    The request log's and :class:`~eifi1_server_kit.metrics.MetricsMiddleware`'s (0.34)."""
    return method if method in _METHODS else "OTHER"


def route_template(scope: Scope) -> str | None:
    """The matched route's path template, as the app serves it; ``None`` before or without a
    match.

    A FastAPI 0.15x serves an included router's route as the router's own — its
    ``scope["route"]`` is ``/items/{item_id}``, without the ``/api/v1`` it was included at — and
    keeps the inclusion's effective route beside it, whose template has the prefix (Staunlabor
    added its prefix by hand for it). A route on the app (``app_routes.mount``'s, or any FastAPI
    that copies included routes) has the prefix already.
    """
    fastapi_scope = scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        effective = fastapi_scope.get("effective_route_context")
        template = getattr(getattr(effective, "starlette_route", None), "path_format", None) or getattr(
            effective, "path_format", None
        )
        if isinstance(template, str):
            return template
    template = getattr(scope.get("route"), "path_format", None)
    return template if isinstance(template, str) else None


def _secret(key: str, secret_keys: Collection[str]) -> bool:
    name = key.lower()
    return (
        name in secret_keys
        or name.endswith("token")
        or name.startswith("wrapped")
        or any(part in name for part in _SECRET_SUBSTRINGS)
    )


def redact_query(
    query: str, *, secret_keys: Collection[str] = SECRET_KEYS, free_text_keys: Collection[str] = FREE_TEXT_QUERY_KEYS
) -> str:
    """A query string, safe to print (keksdose's): a secret's or a typed text's value is
    ``***``, everything else as it came — which route, which page, which filters were used is
    what the log is for. Segment by segment, so a value left alone is never re-encoded, and a
    segment without ``=`` carries no key to decide on and stays as it is."""
    if not query:
        return query
    out: list[str] = []
    for segment in query.split("&"):
        key, sep, _value = segment.partition("=")
        if not sep:
            out.append(segment)
            continue
        name = urllib.parse.unquote_plus(key)
        out.append(f"{key}=***" if _secret(name, secret_keys) or name.lower() in free_text_keys else segment)
    return "&".join(out)


def _scrubbed(value: object, secret_keys: Collection[str]) -> object:
    if isinstance(value, dict):
        return {
            key: ("***" if _secret(key, secret_keys) else _scrubbed(item, secret_keys)) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrubbed(item, secret_keys) for item in value]
    return value


def redact_body(raw: bytes, *, secret_keys: Collection[str] = SECRET_KEYS) -> str | None:
    """A JSON body, safe to print, or ``None`` when there is no safe way to print it
    (keksdose's).

    Redacted on PARSED JSON — a regex over the bytes stops at the first escaped quote of a typed
    value, and humans type quotes — every secret key's whole value replaced, whatever its shape.
    A body that does not parse, or a JSON scalar (no key to decide with), is ``None``: never the
    raw text. Non-ASCII is escaped, so a lone surrogate a browser sent cannot make the log line
    unprintable, and a body nested too deep to parse is ``None``, never a failed request.
    """
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict | list):
            return None
        return json.dumps(_scrubbed(parsed, secret_keys), separators=(",", ":"))
    except ValueError, TypeError, RecursionError:
        return None


def _declares_json(content_type: str) -> bool:
    """FastAPI's rule for a body it parses as JSON: ``application/json`` or ``application/*+json``."""
    maintype, _, subtype = content_type.partition(";")[0].strip().lower().partition("/")
    return maintype == "application" and (subtype == "json" or subtype.endswith("+json"))


def _spelt(path: str) -> str:
    """A path as a prefix match reads it: runs of slashes squeezed, lower case."""
    return "/" + "/".join(segment for segment in path.lower().split("/") if segment)


def _on(switch: Switch) -> bool:
    return switch() if callable(switch) else switch


#: A control character in a path as sent: printed as its escape, so a ``%0A`` cannot start a
#: forged line in a plain-text log.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class _ContentPaths:
    """The route templates whose segments are content (keksdose's map tiles and unsubscribe
    link): a path under one's literal head prints as the template, however it is spelt."""

    def __init__(self, templates: Collection[str]) -> None:
        self._entries: list[tuple[str, str, str]] = []
        for template in sorted(templates):
            head, brace, _ = template.partition("{")
            if not brace:
                raise ValueError(f"a content path is a route template with a {{placeholder}}: {template!r}")
            self._entries.append((head.lower(), template.rpartition("}")[2].lower(), template))

    def printed(self, path: str) -> str:
        spelt = _spelt(path)
        under = [entry for entry in self._entries if spelt.startswith(entry[0])]
        if not under:
            return _CONTROL.sub(lambda char: f"%{ord(char.group()):02X}", path)
        head = max(len(entry[0]) for entry in under)
        under = sorted((entry for entry in under if len(entry[0]) == head), key=lambda entry: -len(entry[1]))
        return next((template for _, tail, template in under if spelt.endswith(tail)), under[-1][2])


class CpuShares:
    """The process's CPU time, shared out among the requests in flight (Staunlabor's).

    Neither clock measures one request on its own: ``time.thread_time`` in the middleware sees
    only the event loop's thread, while FastAPI runs every ``def`` route in a worker thread;
    ``time.process_time`` sees every thread, so a request that overlaps others would be charged
    their CPU too. So every stretch of process CPU between two starts or ends is divided equally
    among the requests in flight during it: a request that ran alone gets exactly its own CPU,
    overlapping ones a fair share, and the shares add up to the process's CPU while it answered.
    CPU spent with nothing in flight is nobody's. Called only from the event loop's thread.
    """

    def __init__(self, clock: Callable[[], float] = time.process_time) -> None:
        self._clock = clock
        self._in_flight = 0
        self._last = clock()
        self._per_request = 0.0

    def _advance(self) -> None:
        now = self._clock()
        if self._in_flight:
            self._per_request += (now - self._last) / self._in_flight
        self._last = now

    def enter(self) -> float:
        """A request starts; the mark to hand back to :meth:`leave`."""
        self._advance()
        self._in_flight += 1
        return self._per_request

    def leave(self, mark: float) -> float:
        """A request ends: its share of the CPU since ``mark``, in seconds."""
        self._advance()
        self._in_flight -= 1
        return self._per_request - mark


def json_lines(stream: TextIO | None = None) -> Callable[[RequestLogLine], None]:
    """The default writer: each line as one JSON object on standard output (or ``stream``), which
    Cloud Run's logging agent parses into the entry's ``jsonPayload``, its ``severity`` the
    entry's. A closed or broken stream is ignored: the line is a measure, never a failure of an
    answer that has already gone out."""

    def write(line: RequestLogLine) -> None:
        out = stream or sys.stdout
        with contextlib.suppress(OSError, ValueError):
            out.write(json.dumps(line, separators=(",", ":")) + "\n")
            out.flush()

    return write


_LEVELS = {"ERROR": logging.ERROR, "WARNING": logging.WARNING, "INFO": logging.INFO}


def _kit_message(line: RequestLogLine) -> str:
    message = str(line["message"])
    if "query" in line:
        message += f" query={line['query']}"
    if "body" in line:
        message += f" body={line['body']}"
    return message


def access_message(line: RequestLogLine) -> str:
    """keksdose's access-log shape, for :func:`log_lines`' ``message`` (0.35)::

        GET /api/v1/transactions?q=***&page=2 -> 200 12.3ms client=203.0.113.7
        POST /api/v1/things -> 500 8.0ms client=203.0.113.7 err=RuntimeError body={"a":1}

    The ``path`` where the line has one (``path=True``), else the ``route``; then the ``query``,
    the status, the time to a tenth of a millisecond, and ``client=``, ``err=`` (the line's
    ``error``) and ``body=`` for each the line carries."""
    text = f"{line['method']} {line.get('path', line['route'])}"
    if "query" in line:
        text += f"?{line['query']}"
    text += f" -> {line['status']} {line['duration_ms']:.1f}ms"
    for key, label in (("client", "client"), ("error", "err"), ("body", "body")):
        if key in line:
            text += f" {label}={line[key]}"
    return text


def log_lines(
    logger: logging.Logger, *, message: Callable[[RequestLogLine], str] | None = None
) -> Callable[[RequestLogLine], None]:
    """A writer for an app that logs through ``logging`` (keksdose's ``keksdose.request``,
    kastlan's ``kastlan.access``): the line's ``message`` — then its ``query`` and ``body``, when
    on — at the line's severity, the whole line as the record's ``request_log``.

    ``message`` writes the record's text from the line instead (:func:`access_message`, keksdose's
    shape). A line with an ``error`` (``errors=True``) is logged with the exception's traceback:
    the middleware writes it while the exception is still being handled."""
    render = message or _kit_message

    def write(line: RequestLogLine) -> None:
        logger.log(
            _LEVELS[str(line["severity"])],
            "%s",
            render(line),
            exc_info=sys.exception() if "error" in line else None,
            extra={"request_log": line},
        )

    return write


class RequestLogMiddleware:
    """Writes one line for every HTTP request under ``root`` (the module's docstring)::

        app.add_middleware(RequestLogMiddleware, root="/api")  # Staunlabor's JSON lines
        app.add_middleware(RequestLogMiddleware, write=log_lines(logging.getLogger("keksdose.request")),
                           query=True, body=settings.request_log_body, unlogged_bodies={"/api/v1/articles/search"})

    The line: ``severity`` (ERROR for a 5xx, WARNING for a 429, else INFO), ``message``
    (``"GET /api/v1/x/{id} 200 12 ms"``), ``event`` (:data:`EVENT`), ``route`` (the template, or
    :data:`UNMATCHED`), ``method`` (``OTHER`` for one no route can have), ``status`` (500 when the
    app raised before it answered, :data:`CLIENT_CLOSED_REQUEST` when it was cancelled before),
    ``duration_ms``, ``cpu_ms`` (:class:`CpuShares`), ``cold`` (the first request this middleware
    saw: one app per process, so the request that met a fresh instance), ``budget_refused`` (a 429
    the app answered itself — a per-address budget), each of ``flags`` (``{"cached":
    ("x-app-cache", "hit")}``: true when the answer carries that header with that value), and,
    switched on:

    * ``query=True`` — the query string through :func:`redact_query` (``secret_keys``,
      ``free_text_keys``), when there is one;
    * ``body=True`` — a POST's, PUT's or PATCH's body: a JSON body of a declared length up to
      1 MB, as the route read it, through :func:`redact_body` and cut at 1,000 characters;
      otherwise a note — ``<N bytes, not JSON>``, ``<N bytes, not read>`` (too long, of no
      declared length, or the route never read it) — and ``<not logged>`` for a path under one
      of ``unlogged_bodies`` (matched as a prefix, slashes squeezed and in any case, so a
      spelling that reaches no route prints nothing either). A body-less write has no ``body``;
    * ``client=True`` (0.35) — ``client``, the address the request came from (the ASGI server's
      peer, ``?`` without one): only for an app whose privacy policy names it (keksdose's);
    * ``path=True`` (0.35) — ``path``, the path as sent, which the ``message`` then names in place
      of the template: only for an app that logs it on purpose (keksdose's). A path under one of
      ``content_paths`` — route templates whose segments are content, a map tile's
      ``/api/v1/map/tiles/{z}/{x}/{y}.png`` (a place) or ``/api/v1/notifications/unsubscribe/{token}``
      (a credential) — prints as that template however it is spelt, matched by the template's
      literal head (up to its first ``{``) as a prefix, slashes squeezed and in any case, so a
      request no route matches cannot print it either; several under one head part by their
      literal ends (``…/{token}/all`` apart from ``…/{token}``), the one with the shortest end
      when the path has none of them. A control character prints as its ``%XX`` escape;
    * ``errors=True`` (0.35) — ``error``, the class of the exception the app raised; :func:`log_lines`
      logs the line with its traceback.

    ``enabled``, ``query``, ``body`` and ``client`` are :data:`Switch` es: a bool, or a function
    read on every request (keksdose's settings, which a test flips). Off, ``enabled`` passes the
    request through with no line.

    The severity (0.35): ``client_errors=True`` makes every 4xx the app answered a WARNING, not
    only a 429; ``slow_after`` (seconds) makes a request that took longer a WARNING at least;
    ``error_severity="raised"`` makes only a request the app raised on an ERROR, and a 5xx it
    answered itself (keksdose's 502 for an address service that did not answer) a WARNING.
    keksdose's rule is all three.

    **A cancel is no server error** (0.35): a ``BaseException`` that is no ``Exception`` — the
    ``asyncio.CancelledError`` of a client that hung up or a server that stops, a
    ``KeyboardInterrupt`` — writes the line of a request its client never got an answer to,
    :data:`CLIENT_CLOSED_REQUEST` (499), or the status of an answer that had started; rated as a
    request that did not raise (INFO, unless it was slow or an answer's status says otherwise), with
    no ``error`` and so no traceback; then it goes on. An ``Exception`` is the raised request above.

    ``root`` is the prefix the log covers (``None``: every HTTP request); ``write`` takes each
    line (:func:`json_lines` by default, :func:`log_lines` for ``logging``).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        root: str | None = "/api",
        write: Callable[[RequestLogLine], None] | None = None,
        enabled: Switch = True,
        query: Switch = False,
        body: Switch = False,
        client: Switch = False,
        path: bool = False,
        content_paths: Collection[str] = (),
        errors: bool = False,
        client_errors: bool = False,
        slow_after: float | None = None,
        error_severity: Literal["5xx", "raised"] = "5xx",
        unlogged_bodies: Collection[str] = (),
        secret_keys: Collection[str] = SECRET_KEYS,
        free_text_keys: Collection[str] = FREE_TEXT_QUERY_KEYS,
        flags: Mapping[str, tuple[str, str]] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        cpu: CpuShares | None = None,
    ) -> None:
        self.app = app
        self._root = root.rstrip("/") if root else None
        self._write = write or json_lines()
        self._enabled = enabled
        self._query = query
        self._body = body
        self._client = client
        self._path = path
        self._content = _ContentPaths(content_paths)
        self._errors = errors
        self._client_errors = client_errors
        self._slow_after = slow_after
        self._error_on_raise = error_severity == "raised"
        self._unlogged = tuple(_spelt(prefix) for prefix in unlogged_bodies)
        self._secret_keys = frozenset(key.lower() for key in secret_keys)
        self._free_text_keys = frozenset(key.lower() for key in free_text_keys)
        self._flags = {
            name: (header.lower().encode("latin-1"), value.encode("latin-1"))
            for name, (header, value) in (flags or {}).items()
        }
        self._clock = clock
        self._cpu = cpu or CpuShares()
        self._served = False

    def _covers(self, path: str) -> bool:
        return self._root is None or path == self._root or path.startswith(self._root + "/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._covers(scope.get("path", "")) or not _on(self._enabled):
            await self.app(scope, receive, send)
            return
        cold = not self._served
        self._served = True
        status = 500  # what the client gets when the app raises before it answers
        answered = False
        flagged: dict[str, bool] = dict.fromkeys(self._flags, False)
        body = _BodyNote(scope, self._unlogged) if scope.get("method") in _WRITES and _on(self._body) else None
        request = _Request(query=_on(self._query), client=_on(self._client), cold=cold, body=body)

        async def noting_send(message: Message) -> None:
            nonlocal status, answered
            if message["type"] == "http.response.start":
                status, answered = message["status"], True
                headers = message.get("headers", [])
                for name, (header, value) in self._flags.items():
                    flagged[name] = any(key.lower() == header and got == value for key, got in headers)
            await send(message)

        started = self._clock()
        mark = self._cpu.enter()
        try:
            await self.app(scope, body.tee(receive) if body is not None else receive, noting_send)
        except Exception as exc:
            # Written while the exception is being handled, so a writer can log its traceback.
            seconds, cpu_seconds = self._clock() - started, self._cpu.leave(mark)
            self._write(self._line(scope, request, status, answered, seconds, cpu_seconds, flagged, exc))
            raise
        except BaseException:
            # A cancel (the client hung up, the server stops) is no Exception and no server error:
            # a request its client never got an answer to, unless one had started, and no error.
            seconds, cpu_seconds = self._clock() - started, self._cpu.leave(mark)
            status = status if answered else CLIENT_CLOSED_REQUEST
            self._write(self._line(scope, request, status, answered, seconds, cpu_seconds, flagged, None))
            raise
        seconds, cpu_seconds = self._clock() - started, self._cpu.leave(mark)
        self._write(self._line(scope, request, status, answered, seconds, cpu_seconds, flagged, None))

    def _severity(self, status: int, answered: bool, seconds: float, raised: bool) -> str:
        if raised if self._error_on_raise else status >= 500:
            return "ERROR"
        if (
            status == 429
            or status >= 500
            or (self._client_errors and answered and status >= 400)
            or (self._slow_after is not None and seconds > self._slow_after)
        ):
            return "WARNING"
        return "INFO"

    def _line(
        self,
        scope: Scope,
        request: _Request,
        status: int,
        answered: bool,
        seconds: float,
        cpu_seconds: float,
        flagged: Mapping[str, bool],
        raised: BaseException | None,
    ) -> RequestLogLine:
        route = route_template(scope) or UNMATCHED
        path = self._content.printed(scope.get("path", "")) if self._path else None
        method = method_label(scope["method"])
        duration_ms = round(seconds * 1000, 1)
        line: RequestLogLine = {
            "severity": self._severity(status, answered, seconds, raised is not None),
            "message": f"{method} {route if path is None else path} {status} {duration_ms:.0f} ms",
            "event": EVENT,
            "route": route,
            "method": method,
            "status": status,
            "duration_ms": duration_ms,
            "cpu_ms": round(cpu_seconds * 1000, 1),
            "cold": request.cold,
            "budget_refused": status == 429,
            **flagged,
        }
        if path is not None:
            line["path"] = path
        if request.client:
            peer = scope.get("client")
            line["client"] = peer[0] if peer else "?"
        if self._errors and raised is not None:
            line["error"] = type(raised).__name__
        if request.query and (raw := scope.get("query_string", b"").decode("latin-1")):
            line["query"] = redact_query(raw, secret_keys=self._secret_keys, free_text_keys=self._free_text_keys)
        if request.body is not None and (note := request.body.note(self._secret_keys)) is not None:
            line["body"] = note
        return line


@dataclass(frozen=True, slots=True)
class _Request:
    """What one request's switches said when it came in."""

    query: bool
    client: bool
    cold: bool
    body: _BodyNote | None


class _BodyNote:
    """A write's body as the route reads it, and what the line may say about it."""

    def __init__(self, scope: Scope, unlogged: tuple[str, ...]) -> None:
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        self._unlogged = any(_spelt(scope.get("path", "")).startswith(prefix) for prefix in unlogged)
        try:
            self._declared: int | None = int(headers[b"content-length"])
        except KeyError, ValueError:
            self._declared = None
        # HTTP/1.1 frames a request body by one of these two headers; neither is no body.
        self._none = self._declared == 0 or (self._declared is None and b"transfer-encoding" not in headers)
        self._json = _declares_json(headers.get(b"content-type", b"").decode("latin-1"))
        self._reading = (
            not self._unlogged
            and not self._none
            and self._json
            and self._declared is not None
            and self._declared <= _MAX_READ
        )
        self._chunks: list[bytes] = []
        self._complete = False

    def tee(self, receive: Receive) -> Receive:
        if not self._reading:
            return receive

        async def reading() -> Message:
            message = await receive()
            if message["type"] == "http.request" and not self._complete:
                self._chunks.append(message.get("body", b""))
                self._complete = not message.get("more_body", False)
            return message

        return reading

    def note(self, secret_keys: Collection[str]) -> str | None:
        if self._unlogged:
            return "<not logged>"
        if self._none:
            return None
        size = "unknown length" if self._declared is None else f"{self._declared} bytes"
        if not self._json:
            return f"<{size}, not JSON>"
        if not self._reading or not self._complete:
            return f"<{size}, not read>"
        raw = b"".join(self._chunks)
        text = redact_body(raw, secret_keys=secret_keys)
        if text is None:
            return f"<{len(raw)} bytes, not JSON>"
        return text if len(text) <= _MAX_BODY else text[:_MAX_BODY] + "…"
