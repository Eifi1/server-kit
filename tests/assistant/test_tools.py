"""Named tools: the arguments a model may pass, the grant, and a failing tool as a result."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from eifi1_server_kit.assistant import NO_TOOLS, DataAccess, Toolkit, ToolOutcome, ToolSpec, coerce_arguments
from eifi1_server_kit.assistant.tools import loggable

PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "from_date": {"type": "string", "format": "date"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 15},
        "share": {"type": "number"},
        "flag": {"type": "boolean"},
        "group": {"type": "string", "enum": ["month", "week"]},
        "query": {"type": "string"},
        "nested": {"type": "object"},
    },
    "required": [],
}


def test_only_declared_properties_survive_coerced_to_their_type() -> None:
    raw = {
        "from_date": "2026-07-01T00:00:00",
        "limit": "-1",
        "share": "0.5",
        "flag": 1,
        "group": "week",
        "query": "  rent ",
        "nested": {"x": 1},
        "budget_id": "somebody-elses",
    }
    assert coerce_arguments(PARAMETERS, raw) == {
        "from_date": date(2026, 7, 1),
        "limit": 1,
        "share": 0.5,
        "flag": True,
        "group": "week",
        "query": "rent",
    }
    assert coerce_arguments(PARAMETERS, {"limit": 99})["limit"] == 15


def test_a_value_that_cannot_be_coerced_is_dropped() -> None:
    raw = {"from_date": "2026-13-45", "limit": "many", "share": None, "group": "year"}
    assert coerce_arguments(PARAMETERS, raw) == {}
    assert coerce_arguments(PARAMETERS, None) == {}
    assert coerce_arguments({}, {"x": 1}) == {}
    assert coerce_arguments({"properties": {"n": {"type": "integer"}}}, {"n": "3"}) == {"n": 3}


def test_loggable_writes_dates_as_iso() -> None:
    assert loggable({"from_date": date(2026, 7, 1), "limit": 3}) == {"from_date": "2026-07-01", "limit": 3}


@dataclass
class Context:
    budget: str
    isolated: list[str] = field(default_factory=list)


async def spend(context: Context, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {"headline": f"You spent 40 in {context.budget}.", "rows": [], "args": loggable(arguments)}


async def broken(context: Context, arguments: dict[str, Any]) -> Mapping[str, Any]:
    raise RuntimeError("relation does not exist" + "!" * 300)


async def quiet(context: Context, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {"rows": []}


SPEND = ToolSpec[Context](
    name="spend_by_category",
    description="Spending per category.",
    parameters=PARAMETERS,
    topic_id="report.spending",
    run=spend,
)
BROKEN = ToolSpec[Context](name="broken", description="Fails.", parameters={}, topic_id=None, run=broken)
QUIET = ToolSpec[Context](name="quiet", description="No headline.", parameters={}, topic_id="page.x", run=quiet)


async def test_a_granted_toolkit_runs_its_tools_on_its_context() -> None:
    toolkit = Toolkit.granted([SPEND, BROKEN, QUIET], DataAccess(True), Context("Home"))
    assert toolkit.enabled and toolkit.reason is None
    assert [d["name"] for d in toolkit.declarations()] == ["spend_by_category", "broken", "quiet"]
    assert toolkit.declarations()[0]["parameters"] == PARAMETERS
    outcome = await toolkit.run("spend_by_category", {"limit": 3, "budget_id": 7, "from_date": date(2026, 1, 1)})
    assert outcome.ok and outcome.headline == "You spent 40 in Home."
    assert outcome.arguments == {"limit": 3, "from_date": "2026-01-01"}
    assert outcome.as_log() == {
        "name": "spend_by_category",
        "arguments": {"limit": 3, "from_date": "2026-01-01"},
        "ok": True,
        "topic_id": "report.spending",
    }
    assert (await toolkit.run("quiet", None)).headline == ""


async def test_a_failed_tool_is_a_result_with_its_error_cut() -> None:
    toolkit = Toolkit.granted([BROKEN], DataAccess(True), Context("Home"))
    outcome = await toolkit.run("broken", {})
    assert not outcome.ok and outcome.error is not None and len(outcome.error) == 200
    assert outcome.payload == {"error": outcome.error}
    assert outcome.as_log()["error"] == outcome.error


async def test_a_refused_grant_has_no_tools_and_says_why() -> None:
    toolkit = Toolkit.granted([SPEND], DataAccess(False, "opted_out"), Context("Home"))
    assert not toolkit.enabled and toolkit.reason == "opted_out" and toolkit.declarations() == []
    outcome = await toolkit.run("spend_by_category", {})
    assert outcome == ToolOutcome(
        name="spend_by_category", arguments={}, ok=False, payload={"error": "unknown tool"}, error="unknown tool"
    )
    assert not NO_TOOLS.enabled
    assert (await NO_TOOLS.run("spend_by_category", {})).error == "unknown tool"


async def test_each_run_is_isolated_when_the_app_says_how() -> None:
    @asynccontextmanager
    async def savepoint(context: Context) -> AsyncGenerator[None]:
        context.isolated.append("begin")
        try:
            yield
        finally:
            context.isolated.append("end")

    context = Context("Home")
    toolkit = Toolkit.granted([SPEND, BROKEN], DataAccess(True), context, isolate=savepoint)
    assert (await toolkit.run("spend_by_category", {})).ok
    assert not (await toolkit.run("broken", {})).ok
    assert context.isolated == ["begin", "end", "begin", "end"]
