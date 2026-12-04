"""The request log (``eifi1_server_kit.request_log``, round A of the kit inventory A10):
Staunlabor's line of the route's template and its measures, keksdose's redacted query and body,
nothing of the visitor.

No ``from __future__ import annotations``: the routes below are read by FastAPI.
"""

import asyncio
import io
import json
import logging
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.applications import Starlette

from eifi1_server_kit.request_log import (
    CLIENT_CLOSED_REQUEST,
    EVENT,
    FREE_TEXT_QUERY_KEYS,
    UNMATCHED,
    CpuShares,
    RequestLogLine,
    RequestLogMiddleware,
    access_message,
    json_lines,
    log_lines,
    redact_body,
    redact_query,
    route_template,
)

TOKEN = "tok_9f8e7d6c5b4a"


def _app(lines: list[RequestLogLine], **options: Any) -> FastAPI:
    app = FastAPI()
    router = APIRouter(prefix="/things")

    @router.get("/{thing_id}")
    async def read_thing(thing_id: int) -> dict[str, int]:
        return {"id": thing_id}

    @router.post("/{thing_id}/notes")
    async def add_note(thing_id: int, request: Request) -> Any:
        return await request.json()

    @router.post("/{thing_id}/upload")
    async def upload(thing_id: int, request: Request) -> int:
        return len(await request.body())

    @router.post("/{thing_id}/ignore")
    async def ignore(thing_id: int) -> None:
        return None

    @router.get("/{thing_id}/crash")
    async def crash(thing_id: int) -> None:
        raise RuntimeError("down")

    @router.get("/{thing_id}/busy")
    async def busy(thing_id: int) -> JSONResponse:
        return JSONResponse({"detail": "Too many"}, status_code=429, headers={"x-app-cache": "hit"})

    @router.get("/{thing_id}/upstream")
    async def upstream(thing_id: int) -> JSONResponse:
        return JSONResponse({"detail": "The address service did not answer."}, status_code=502)

    app.include_router(router, prefix="/api/v1")

    @app.get("/health")
    async def health() -> str:
        return "ok"

    app.add_middleware(RequestLogMiddleware, **({"write": lines.append} | options))
    return app


async def _send(app: Any, method: str, url: str, **kwargs: Any) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, **kwargs)


async def test_a_line_names_the_route_s_template_and_its_measures() -> None:
    lines: list[RequestLogLine] = []
    app = _app(lines)
    await _send(app, "GET", "/api/v1/things/42")
    await _send(app, "GET", "/api/v1/things/43")
    first, second = lines
    assert first["event"] == EVENT and first["route"] == "/api/v1/things/{thing_id}"
    assert (first["method"], first["status"], first["severity"]) == ("GET", 200, "INFO")
    assert first["message"] == f"GET /api/v1/things/{{thing_id}} 200 {first['duration_ms']:.0f} ms"
    assert isinstance(first["duration_ms"], float) and isinstance(first["cpu_ms"], float)
    assert (first["cold"], second["cold"]) == (True, False)
    assert first["budget_refused"] is False
    assert "42" not in json.dumps(first)
    assert set(first) == {
        "severity",
        "message",
        "event",
        "route",
        "method",
        "status",
        "duration_ms",
        "cpu_ms",
        "cold",
        "budget_refused",
    }


async def test_nothing_outside_the_root_and_everything_without_one() -> None:
    lines: list[RequestLogLine] = []
    await _send(_app(lines), "GET", "/health")
    await _send(_app(lines), "GET", "/apiary")
    assert lines == []
    await _send(_app(lines, root=None), "GET", "/health")
    assert [line["route"] for line in lines] == ["/health"]
    await _send(_app(lines, root="/api/"), "GET", "/api")
    assert lines[-1]["route"] == UNMATCHED


async def test_an_unmatched_request_never_writes_its_path() -> None:
    lines: list[RequestLogLine] = []
    await _send(_app(lines), "GET", f"/api/v1/unsubscribe/{TOKEN}")
    (line,) = lines
    assert (line["route"], line["status"]) == (UNMATCHED, 404)
    assert TOKEN not in json.dumps(line)


async def test_a_crash_is_a_500_error_line_and_a_budget_s_429_a_warning() -> None:
    lines: list[RequestLogLine] = []
    app = _app(lines, flags={"cached": ("X-App-Cache", "hit")})
    await _send(app, "GET", "/api/v1/things/1/crash")
    await _send(app, "GET", "/api/v1/things/1/busy")
    await _send(app, "GET", "/api/v1/things/1")
    crashed, refused, plain = lines
    assert (crashed["status"], crashed["severity"], crashed["cached"]) == (500, "ERROR", False)
    assert (refused["status"], refused["severity"], refused["budget_refused"], refused["cached"]) == (
        429,
        "WARNING",
        True,
        True,
    )
    assert plain["cached"] is False


async def test_a_method_no_route_can_have_is_other() -> None:
    lines: list[RequestLogLine] = []
    await _send(_app(lines), "BREW", "/api/v1/things/1")
    assert lines[0]["method"] == "OTHER"


# --- the query ---------------------------------------------------------------------------------


async def test_the_query_is_off_by_default_and_redacted_when_on() -> None:
    lines: list[RequestLogLine] = []
    url = f"/api/v1/things/1?page=2&q=my+clinic&refresh_token={TOKEN}&flag&payee=Dr+X"
    await _send(_app(lines), "GET", url)
    assert "query" not in lines[0]
    await _send(_app(lines, query=True, free_text_keys=FREE_TEXT_QUERY_KEYS | {"payee"}), "GET", url)
    assert lines[1]["query"] == "page=2&q=***&refresh_token=***&flag&payee=***"
    await _send(_app(lines, query=True), "GET", "/api/v1/things/1")
    assert "query" not in lines[2]


def test_redact_query_keeps_what_it_does_not_redact_as_it_came() -> None:
    assert redact_query("") == ""
    assert redact_query("a=%C3%A4&Token=x&new_Password=y&wrapped_dek=z&search=hi") == (
        "a=%C3%A4&Token=***&new_Password=***&wrapped_dek=***&search=***"
    )
    assert redact_query("code=123456", secret_keys=()) == "code=123456"


# --- the body ----------------------------------------------------------------------------------


async def test_a_json_write_s_body_is_redacted_and_the_route_gets_it_whole() -> None:
    lines: list[RequestLogLine] = []
    body = {"text": "a note", "password": "hunter2", "nested": [{"refresh_token": TOKEN, "n": 1}]}
    response = await _send(_app(lines, body=True), "POST", "/api/v1/things/1/notes", json=body)
    assert response.json() == body
    assert json.loads(str(lines[0]["body"])) == {
        "text": "a note",
        "password": "***",
        "nested": [{"refresh_token": "***", "n": 1}],
    }
    assert TOKEN not in json.dumps(lines[0]) and "hunter2" not in json.dumps(lines[0])


async def test_a_body_is_never_printed_for_an_unlogged_path_however_it_is_spelt() -> None:
    lines: list[RequestLogLine] = []
    app = _app(lines, body=True, unlogged_bodies={"/api/v1/things/1/notes"})
    for url in ("/api/v1/things/1/notes", "/api/v1//things/1/notes/", "/api/v1/things/1/Notes"):
        await _send(app, "POST", url, json={"items": ["milk", "a pregnancy test"]})
    assert [line["body"] for line in lines] == ["<not logged>"] * 3


async def test_what_the_body_note_says_when_it_prints_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[RequestLogLine] = []
    app = _app(lines, body=True)
    await _send(app, "POST", "/api/v1/things/1/upload", content=b"\x89PNG....", headers={"content-type": "image/png"})
    await _send(
        app, "POST", "/api/v1/things/1/upload", content=b"{not json", headers={"content-type": "application/json"}
    )
    await _send(app, "POST", "/api/v1/things/1/upload", content=b"42", headers={"content-type": "application/json"})
    await _send(app, "POST", "/api/v1/things/1/ignore", json={"never": "read"})
    await _send(app, "POST", "/api/v1/things/1/upload", content=b"", headers={"content-type": "application/json"})

    async def chunks() -> Any:
        yield b'{"a": '
        yield b"1}"

    await _send(app, "POST", "/api/v1/things/1/upload", content=chunks(), headers={"content-type": "application/json"})
    await _send(app, "GET", "/api/v1/things/1", headers={"content-type": "application/json"})
    notes = [line.get("body") for line in lines]
    assert notes == [
        "<8 bytes, not JSON>",
        "<9 bytes, not JSON>",
        "<2 bytes, not JSON>",
        "<16 bytes, not read>",  # the route never read it
        None,  # no body at all
        "<unknown length, not read>",  # chunked: any size
        None,  # a read: no body logged
    ]


async def test_a_large_body_is_not_read_and_a_long_one_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    import eifi1_server_kit.request_log as request_log

    lines: list[RequestLogLine] = []
    app = _app(lines, body=True)
    await _send(app, "POST", "/api/v1/things/1/notes", json={"text": "x" * 2000})
    assert str(lines[0]["body"]).endswith("…") and len(str(lines[0]["body"])) == 1001
    monkeypatch.setattr(request_log, "_MAX_READ", 10)
    await _send(app, "POST", "/api/v1/things/1/notes", json={"text": "more than ten bytes"})
    assert lines[1]["body"] == "<30 bytes, not read>"


def test_redact_body_prints_only_what_parses_to_keys() -> None:
    assert redact_body(b'{"query": "Sesamstrasse \\"Nord\\" 42"}') == '{"query":"***"}'
    assert redact_body(b'"a scalar"') is None
    assert redact_body(b"not json") is None
    assert redact_body(b"[" * 100_000 + b"]" * 100_000) is None  # too deep: never a failed request
    assert redact_body(b'["\\ud800"]') == '["\\ud800"]'  # a lone surrogate stays printable


# --- the writers and the measures --------------------------------------------------------------


async def test_the_default_writer_is_one_json_line_on_standard_output(capsys: pytest.CaptureFixture[str]) -> None:
    app = Starlette()
    app.add_middleware(RequestLogMiddleware)
    await _send(app, "GET", "/api/anything")
    (printed,) = capsys.readouterr().out.splitlines()
    assert json.loads(printed)["route"] == UNMATCHED


def test_a_broken_stream_costs_the_answer_nothing() -> None:
    stream = io.StringIO()
    stream.close()
    json_lines(stream)({"route": "x"})
    open_stream = io.StringIO()
    json_lines(open_stream)({"route": "x"})
    assert json.loads(open_stream.getvalue()) == {"route": "x"}


async def test_log_lines_logs_the_message_at_the_line_s_severity(caplog: pytest.LogCaptureFixture) -> None:
    lines: list[RequestLogLine] = []
    logger = logging.getLogger("demoapp.request")
    writer = log_lines(logger)

    def both(line: RequestLogLine) -> None:
        lines.append(line)
        writer(line)

    app = _app([], write=both, query=True, body=True)
    with caplog.at_level(logging.INFO, logger="demoapp.request"):
        await _send(app, "POST", "/api/v1/things/1/notes?page=2", json={"a": 1})
        await _send(app, "GET", "/api/v1/things/1/crash")
    ok, crashed = caplog.records
    assert ok.levelno == logging.INFO and ok.getMessage().endswith(' query=page=2 body={"a":1}')
    assert crashed.levelno == logging.ERROR and crashed.getMessage().startswith(
        "GET /api/v1/things/{thing_id}/crash 500"
    )
    assert ok.request_log == lines[0]  # type: ignore[attr-defined]


def test_cpu_is_shared_among_the_requests_in_flight() -> None:
    now = [0.0]
    cpu = CpuShares(clock=lambda: now[0])
    alone = cpu.enter()
    now[0] = 1.0
    assert cpu.leave(alone) == 1.0
    now[0] = 5.0  # nobody's
    first = cpu.enter()
    now[0] = 6.0
    second = cpu.enter()
    now[0] = 8.0
    assert cpu.leave(first) == 2.0  # 1 alone, then half of 2
    now[0] = 9.0
    assert cpu.leave(second) == 2.0  # half of 2, then 1 alone


def test_the_template_is_read_from_the_scope() -> None:
    class Route:
        path_format = "/x/{id}"

    class Effective:
        path_format = "/api/v1/x/{id}"
        starlette_route = None

    assert route_template({"route": Route()}) == "/x/{id}"
    assert route_template({"route": Route(), "fastapi": {"effective_route_context": Effective()}}) == "/api/v1/x/{id}"
    assert route_template({"fastapi": {}}) is None
    assert route_template({}) is None


async def test_the_tee_keeps_the_body_once_and_passes_every_message_on() -> None:
    """A route that listens for the disconnect after the body (a streaming answer) asks
    ``receive`` again: the message goes on, and the body read stays the one logged."""
    lines: list[RequestLogLine] = []
    messages = [
        {"type": "http.request", "body": b'{"a":', "more_body": True},
        {"type": "http.request", "body": b"1}", "more_body": False},
        {"type": "http.request", "body": b"ignored", "more_body": False},
        {"type": "http.disconnect"},
    ]
    seen: list[str] = []

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        for _ in messages:
            seen.append((await receive())["type"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Any:
        return messages[len(seen)]

    async def send(message: Any) -> None:
        return None

    middleware = RequestLogMiddleware(inner, write=lines.append, body=True)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/raw",
        "query_string": b"",
        "headers": [(b"content-length", b"7"), (b"content-type", b"application/json")],
    }
    await middleware(scope, receive, send)
    assert seen == ["http.request", "http.request", "http.request", "http.disconnect"]
    assert lines[0]["body"] == '{"a":1}' and lines[0]["status"] == 204


# --- keksdose's own line (0.35): the path, the address, the severity, the switches ------------


async def test_path_mode_names_the_path_and_prints_content_paths_as_their_template() -> None:
    lines: list[RequestLogLine] = []
    app = _app(
        lines,
        path=True,
        content_paths={
            "/api/v1/map/tiles/{z}/{x}/{y}.png",
            "/api/v1/notifications/unsubscribe/{token}",
            "/api/v1/notifications/unsubscribe/{token}/all",
        },
    )
    for url in (
        "/api/v1/things/42",
        "/api/v1/map/tiles/16/34322/22950.png",
        "/api/v1/map/tiles/16/34322/22951.jpg",  # no route, no tail of any: still the template
        f"/api/v1/notifications/unsubscribe/{TOKEN}",
        f"/api/v1/notifications/unsubscribe/{TOKEN}/all",
        f"/api/v1//Notifications/unsubscribe/{TOKEN}/",
        "/api/v1/map/tiles",  # not under the head: nothing of a place in it
        "/api/v1/things/a%0Aforged",
    ):
        await _send(app, "GET", url)
    assert [line["path"] for line in lines] == [
        "/api/v1/things/42",
        "/api/v1/map/tiles/{z}/{x}/{y}.png",
        "/api/v1/map/tiles/{z}/{x}/{y}.png",
        "/api/v1/notifications/unsubscribe/{token}",
        "/api/v1/notifications/unsubscribe/{token}/all",
        "/api/v1/notifications/unsubscribe/{token}",
        "/api/v1/map/tiles",
        "/api/v1/things/a%0Aforged",
    ]
    assert lines[0]["route"] == "/api/v1/things/{thing_id}"  # the template stays beside it
    assert lines[0]["message"] == f"GET /api/v1/things/42 200 {lines[0]['duration_ms']:.0f} ms"
    assert not any(part in json.dumps(lines) for part in (TOKEN, "34322", "22950", "22951"))


def test_a_content_path_is_a_template() -> None:
    with pytest.raises(ValueError, match="placeholder"):
        RequestLogMiddleware(_app([]), content_paths={"/api/v1/map/tiles/"})


async def test_the_address_is_off_by_default_and_the_peer_s_when_on() -> None:
    lines: list[RequestLogLine] = []
    await _send(_app(lines), "GET", "/api/v1/things/1")
    await _send(_app(lines, client=True), "GET", "/api/v1/things/1")
    assert "client" not in lines[0] and lines[1]["client"] == "127.0.0.1"

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Any:
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        return None

    scope = {"type": "http", "method": "GET", "path": "/api/x", "query_string": b"", "headers": []}
    await RequestLogMiddleware(inner, write=lines.append, client=True)(scope, receive, send)
    assert lines[2]["client"] == "?"


async def test_keksdose_s_severity_rule_is_three_options() -> None:
    lines: list[RequestLogLine] = []
    keksdose: dict[str, Any] = {"client_errors": True, "slow_after": 1.0, "error_severity": "raised"}
    for options in ({}, keksdose):
        app = _app(lines, **options)
        for url in ("/api/v1/things/1", "/api/v1/missing", "/api/v1/things/1/upstream", "/api/v1/things/1/crash"):
            await _send(app, "GET", url)
    # The kit's rule: a 5xx is an ERROR, answered or raised; a 404 or a slow answer is not news.
    # keksdose's: an ERROR only when the app raised; every 4xx, an answered 5xx and anything
    # over a second a WARNING.
    assert [(line["status"], line["severity"]) for line in lines] == [
        (200, "INFO"),
        (404, "INFO"),
        (502, "ERROR"),
        (500, "ERROR"),
        (200, "INFO"),
        (404, "WARNING"),
        (502, "WARNING"),
        (500, "ERROR"),
    ]
    ticks = iter([10.0, 11.5, 20.0, 21.0])
    app = _app(lines, **keksdose, clock=lambda: next(ticks))
    await _send(app, "GET", "/api/v1/things/1")  # 1.5 s
    await _send(app, "GET", "/api/v1/things/1")  # 1 s: not over it
    assert [line["severity"] for line in lines[-2:]] == ["WARNING", "INFO"]


async def test_the_switches_are_read_on_every_request() -> None:
    lines: list[RequestLogLine] = []
    settings = {"log": True, "body": False, "query": False, "client": False}
    app = _app(
        lines,
        enabled=lambda: settings["log"],
        body=lambda: settings["body"],
        query=lambda: settings["query"],
        client=lambda: settings["client"],
    )
    await _send(app, "POST", "/api/v1/things/1/notes?page=2", json={"a": 1})
    settings.update(body=True, query=True, client=True)
    await _send(app, "POST", "/api/v1/things/1/notes?page=2", json={"a": 1})
    settings["log"] = False
    await _send(app, "POST", "/api/v1/things/1/notes?page=2", json={"a": 1})
    first, second = lines
    assert not {"body", "query", "client"} & set(first)
    assert (second["body"], second["query"], second["client"]) == ('{"a":1}', "page=2", "127.0.0.1")
    assert (first["cold"], second["cold"]) == (True, False)


async def test_an_error_names_its_class_and_log_lines_logs_its_traceback(caplog: pytest.LogCaptureFixture) -> None:
    lines: list[RequestLogLine] = []
    writer = log_lines(logging.getLogger("demoapp.request"), message=access_message)

    def both(line: RequestLogLine) -> None:
        lines.append(line)
        writer(line)

    app = _app([], write=both, errors=True, path=True, client=True, query=True, body=True)
    with caplog.at_level(logging.INFO, logger="demoapp.request"):
        await _send(app, "GET", "/api/v1/things/1/crash?page=2")
        await _send(app, "POST", "/api/v1/things/1/upload", json={"password": "hunter2"})
    crashed, wrote = caplog.records
    assert lines[0]["error"] == "RuntimeError" and "error" not in lines[1]
    assert crashed.levelno == logging.ERROR
    assert crashed.exc_info and isinstance(crashed.exc_info[1], RuntimeError)
    assert crashed.getMessage() == (
        f"GET /api/v1/things/1/crash?page=2 -> 500 {lines[0]['duration_ms']:.1f}ms client=127.0.0.1 err=RuntimeError"
    )
    assert wrote.exc_info is None
    assert wrote.getMessage() == (
        f'POST /api/v1/things/1/upload -> 200 {lines[1]["duration_ms"]:.1f}ms client=127.0.0.1 body={{"password":"***"}}'
    )
    plain: list[RequestLogLine] = []
    await _send(_app(plain), "GET", "/api/v1/things/1/crash")
    assert "error" not in plain[0]


# --- a cancel (0.35): the client hung up or the server stops, which is no server error ---------


def _raising(error: BaseException, *, answer_first: bool) -> Any:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        if answer_first:
            await send({"type": "http.response.start", "status": 200, "headers": []})
        raise error

    return app


async def _drive(middleware: RequestLogMiddleware) -> None:
    scope = {"type": "http", "method": "GET", "path": "/api/v1/things/1", "query_string": b"", "headers": []}

    async def receive() -> Any:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        return None

    await middleware(scope, receive, send)


@pytest.mark.parametrize("error_severity", ["5xx", "raised"])
async def test_a_cancel_is_a_499_info_line_with_no_error_and_goes_on(
    error_severity: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A cancel before the answer is the client's 499, after it the answer's status; neither is
    an ERROR, names an error or logs a traceback. What the app raises is as before."""
    lines: list[RequestLogLine] = []
    writer = log_lines(logging.getLogger("demoapp.request"), message=access_message)

    def both(line: RequestLogLine) -> None:
        lines.append(line)
        writer(line)

    def middleware(error: BaseException, *, answer_first: bool = False) -> RequestLogMiddleware:
        app = _raising(error, answer_first=answer_first)
        return RequestLogMiddleware(app, write=both, errors=True, error_severity=error_severity)

    with caplog.at_level(logging.INFO, logger="demoapp.request"):
        with pytest.raises(asyncio.CancelledError):
            await _drive(middleware(asyncio.CancelledError()))
        with pytest.raises(asyncio.CancelledError):
            await _drive(middleware(asyncio.CancelledError(), answer_first=True))
        with pytest.raises(RuntimeError):
            await _drive(middleware(RuntimeError("down")))
    gone, answered, crashed = lines
    assert (gone["status"], gone["severity"], gone["budget_refused"]) == (CLIENT_CLOSED_REQUEST, "INFO", False)
    assert (answered["status"], answered["severity"]) == (200, "INFO")
    assert "error" not in gone and "error" not in answered
    assert (crashed["status"], crashed["severity"], crashed["error"]) == (500, "ERROR", "RuntimeError")
    records = caplog.records
    assert [(record.levelno, record.exc_info) for record in records[:2]] == [(logging.INFO, None)] * 2
    assert records[0].getMessage() == f"GET unmatched -> 499 {gone['duration_ms']:.1f}ms"
    assert records[2].levelno == logging.ERROR
    assert records[2].exc_info and isinstance(records[2].exc_info[1], RuntimeError)


async def test_keksdose_s_rule_rates_a_cancel_as_a_request_that_did_not_raise() -> None:
    """A 499 is no answer of the app's, so ``client_errors`` passes it by; a cancel after more
    than ``slow_after`` is still slow."""
    lines: list[RequestLogLine] = []
    ticks = iter([10.0, 10.2, 20.0, 21.5])
    middleware = RequestLogMiddleware(
        _raising(asyncio.CancelledError(), answer_first=False),
        write=lines.append,
        client_errors=True,
        slow_after=1.0,
        error_severity="raised",
        clock=lambda: next(ticks),
    )
    for _ in range(2):
        with pytest.raises(asyncio.CancelledError):
            await _drive(middleware)
    assert [(line["status"], line["severity"]) for line in lines] == [(499, "INFO"), (499, "WARNING")]


def test_access_message_names_the_route_without_a_path() -> None:
    line: RequestLogLine = {"method": "POST", "route": "/api/upload", "status": 413, "duration_ms": 3.25}
    assert access_message(line) == "POST /api/upload -> 413 3.2ms"
