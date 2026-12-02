"""Named, read-only tools a model may call — the one door from a model to the app's data.

keksdose ``domain/services/assistant_tools.py`` (live #304), its mechanism without its six
report functions: those, the gate that grants them (demo, sealed household, private mode, the
user's yes, the data ceiling) and the context they run in stay the app's. kastlan's assistant
has no tools yet (its plan's phase 2); this is the shape it would take.

**The safety property is structural.** A model is handed a list of named functions with typed
parameters — never a session, a schema or a query — and answers with a CALL by name; the app's
function runs in-process on the request's own context. :func:`coerce_arguments` builds a NEW
argument dict holding only the declared properties, coerced to their declared types, so a
``budget_id`` or an injected string the model adds is simply not carried across. A refused
request is :meth:`Toolkit.granted` with no specs: no path reaches a provider, whatever a prompt
says that week, and the refusal's ``reason`` rides along so the model can say why in one
sentence. A failed tool is a tool RESULT, never a 500; ``isolate`` wraps each run (keksdose: a
SAVEPOINT on the request's session, so a failed tool's SQL error does not abort the turn).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import date
from typing import Any

__all__ = [
    "NO_TOOLS",
    "DataAccess",
    "ToolOutcome",
    "ToolSpec",
    "Toolkit",
    "coerce_arguments",
    "loggable",
]

#: How much of a failed tool's error goes to the model and the log row.
_ERROR_CHARS = 200


@dataclass(frozen=True, slots=True)
class DataAccess:
    """Whether this request may use the data tools, and if not, why — a CODE (keksdose's
    ``demo``, ``sealed``, ``opted_out``, ``quota`` …): the model is told the reason's sentence,
    the client may one day link to the switch that would change it."""

    allowed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolSpec[C]:
    """One named question, its typed argument list, and the screen its answer comes from."""

    name: str
    description: str
    #: JSON Schema, the subset Gemini's function declarations accept: an object with named,
    #: typed ``properties`` and a ``required`` list. Also the allow-list
    #: :func:`coerce_arguments` filters against.
    parameters: Mapping[str, Any]
    #: The corpus topic of the screen the figure lives on: the answer's link.
    topic_id: str | None
    #: ``run(context, arguments)`` → the JSON the model reads; a ``headline`` key, a finished
    #: sentence in the reader's language, is what the corpus provider and the fallback say.
    run: Callable[[C, dict[str, Any]], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolOutcome:
    """What one call produced: ``payload`` goes back to the model, :meth:`as_log` onto the
    answer row (what was asked and run, never what it returned — those are the user's figures)."""

    name: str
    arguments: Mapping[str, Any]
    ok: bool
    payload: Mapping[str, Any]
    topic_id: str | None = None
    headline: str = ""
    error: str | None = None

    def as_log(self) -> dict[str, Any]:
        """``{name, arguments, ok, topic_id}`` (and ``error``): one entry of the answer's
        ``tool_calls``, so a wrong figure can be traced to the tool and the window."""
        return {
            "name": self.name,
            "arguments": dict(self.arguments),
            "ok": self.ok,
            "topic_id": self.topic_id,
            **({"error": self.error} if self.error else {}),
        }


def _clamp(value: int, schema: Mapping[str, Any]) -> int:
    if "minimum" in schema:
        value = max(value, schema["minimum"])
    if "maximum" in schema:
        value = min(value, schema["maximum"])
    return value


def _coerce(value: Any, schema: Mapping[str, Any]) -> Any:
    """``value`` as ``schema`` declares it; raises ``TypeError``/``ValueError``/``LookupError``
    when it cannot be (the caller drops it)."""
    kind = schema.get("type")
    if kind == "integer":
        return _clamp(int(value), schema)
    if kind == "number":
        return float(value)
    if kind == "boolean":
        return bool(value)
    if kind != "string":
        raise TypeError(f"a {kind!r} is not an argument")
    text = str(value).strip()
    enum = schema.get("enum")
    if enum and text not in enum:
        raise LookupError(text)
    # A date the model invented ("2026-13-45") dies here, not in the tool.
    return date.fromisoformat(text[:10]) if schema.get("format") == "date" else text


def coerce_arguments(parameters: Mapping[str, Any], raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """The argument dict a tool runs with: only the declared ``properties``, each coerced to
    its ``type`` (``integer`` clamped to its ``minimum``/``maximum``, ``string`` held to its
    ``enum``, a ``format: date`` string parsed). A value that cannot be coerced is dropped
    rather than failing the turn: the tool's own default beats "last month" where a date was
    wanted."""
    raw = raw or {}
    out: dict[str, Any] = {}
    for key, schema in (parameters.get("properties") or {}).items():
        if key not in raw:
            continue
        try:
            out[key] = _coerce(raw[key], schema)
        except TypeError, ValueError, LookupError:
            continue
    return out


def loggable(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-safe arguments for the answer row: dates as ISO strings."""
    return {key: (value.isoformat() if isinstance(value, date) else value) for key, value in arguments.items()}


@dataclass(frozen=True, slots=True, kw_only=True)
class Toolkit[C]:
    """The tools one request was granted, bound to its context.

    Handed to the model port instead of the context itself: a provider can RUN a named tool
    and nothing else. Empty ``specs`` with a ``reason`` is the refusal — a value, because the
    turn still happens: the assistant answers about the app and says why not about the figures.
    """

    specs: tuple[ToolSpec[C], ...] = ()
    context: C | None = None
    reason: str | None = None
    #: Wraps each run (keksdose: ``lambda ctx: ctx.session.begin_nested()``); none by default.
    isolate: Callable[[C], AbstractAsyncContextManager[Any]] | None = field(default=None, repr=False)

    @classmethod
    def granted(
        cls,
        specs: Sequence[ToolSpec[C]],
        access: DataAccess,
        context: C,
        *,
        isolate: Callable[[C], AbstractAsyncContextManager[Any]] | None = None,
    ) -> Toolkit[C]:
        """``specs`` when ``access`` allows them, none otherwise; the reason either way."""
        return cls(specs=tuple(specs) if access.allowed else (), context=context, reason=access.reason, isolate=isolate)

    @property
    def enabled(self) -> bool:
        return bool(self.specs) and self.context is not None

    def declarations(self) -> list[dict[str, Any]]:
        """The granted tools as function declarations: ``{name, description, parameters}``."""
        return [{"name": s.name, "description": s.description, "parameters": dict(s.parameters)} for s in self.specs]

    async def run(self, name: str, raw_arguments: Mapping[str, Any] | None) -> ToolOutcome:
        """Run one granted tool. A name outside THIS request's grant answers "unknown tool",
        exactly as a tool that never existed: the grant is load-bearing, not advisory."""
        spec = next((s for s in self.specs if s.name == name), None)
        if spec is None or self.context is None:
            return ToolOutcome(
                name=name, arguments={}, ok=False, payload={"error": "unknown tool"}, error="unknown tool"
            )
        context = self.context
        arguments = coerce_arguments(spec.parameters, raw_arguments)
        try:
            async with self.isolate(context) if self.isolate else nullcontext():
                payload = await spec.run(context, arguments)
        except Exception as exc:  # a failed tool is a tool RESULT, never a 500
            error = str(exc)[:_ERROR_CHARS]
            return ToolOutcome(
                name=name,
                arguments=loggable(arguments),
                ok=False,
                payload={"error": error},
                topic_id=spec.topic_id,
                error=error,
            )
        return ToolOutcome(
            name=name,
            arguments=loggable(arguments),
            ok=True,
            payload=payload,
            topic_id=spec.topic_id,
            headline=str(payload.get("headline") or ""),
        )


#: The toolkit of a request nothing granted tools: one object for "no data on this turn".
NO_TOOLS: Toolkit[Any] = Toolkit()
