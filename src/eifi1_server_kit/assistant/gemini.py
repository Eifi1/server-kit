"""The model port on Gemini through Vertex AI: the ``gemini`` extra.

keksdose ``adapters/external/assistant_provider.VertexAssistantProvider`` with the parts of
``_vertex.py`` it calls (the client, the timed call, the outcomes, the tokens), and kastlan's
``VertexAssistantProvider``, which follows it. ``eifi1-server-kit[gemini]`` (``google-genai``);
nothing else in the kit needs it. Keyless: Application Default Credentials (on Cloud Run the
service account, which needs ``roles/aiplatform.user``).

**The model, its region and its limits are the app's configuration**, never the kit's::

    model = GeminiAssistant(
        CORPUS, PROMPTS,
        model=settings.assistant_model_name,  # keksdose gemini-3.5-flash-lite, on "eu"
        location=settings.vertex_location, project=settings.vertex_project or None,
        record=lambda call: metrics.record_ai_call(**dataclasses.asdict(call)),
    )

Both apps' limits are the defaults: temperature 0, 800 output tokens, a 30 s deadline (the
client sets none of its own), thinking off (``thinking_budget=0``: Gemini 2.5 and 3 think by
default, from the same output budget, and a pinned 0 keeps the JSON whole).

**A turn without tools** is one request with ``response_mime_type=application/json``: the
system prompt, the per-question prompt (:func:`~eifi1_server_kit.assistant.prompt.build_prompt`),
and NO tools on the wire. A truncated, empty or unreadable reply raises
:class:`~eifi1_server_kit.assistant.model.AssistantModelError` with the tokens it was billed.

**A turn with tools** (``system_with_tools``, and a toolkit the app's gate granted) is a loop:
the model answers with function CALLS, the toolkit runs at most ``calls_per_round`` of them, the
results go back as function RESPONSES, at most ``tool_rounds`` times — the last round is sent
without tools, so a model that wanted a seventh report answers from what it has. No JSON mime
type there (Gemini refuses it beside function declarations); a reply that is prose rather than
the object is kept as the answer. A failure once a tool ran raises
:class:`~eifi1_server_kit.assistant.model.ToolsRanError`, carrying what ran.

Every request reports one :class:`~eifi1_server_kit.assistant.costs.ModelCall` to ``record``
(``kind`` ``assistant``, ``provider`` ``vertex``), its tokens included wherever a response
exists: a request nobody can see the cost of is the one that surprises the bill. The logs
never quote the reply: it holds the member's question.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from eifi1_server_kit.assistant.corpus import HelpCorpus
from eifi1_server_kit.assistant.costs import ModelCall, RecordCall
from eifi1_server_kit.assistant.model import AssistantAnswer, AssistantModelError, Tokens, ToolsRanError, Turn
from eifi1_server_kit.assistant.prompt import (
    AssistantPrompts,
    answer_from_reply,
    build_prompt,
    coerce_json_object,
    no_data_note,
)
from eifi1_server_kit.assistant.tools import NO_TOOLS, Toolkit

try:
    from google import genai
    from google.genai import types
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.assistant.gemini needs google-genai: install the kit with its gemini extra, "
        "eifi1-server-kit[gemini]."
    ) from exc

__all__ = ["GeminiAssistant", "usage_tokens"]

logger = logging.getLogger("eifi1_server_kit.assistant")

#: A provider's status codes that mean a deadline: Vertex reports one as HTTP 504 or 408.
_DEADLINE_CODES = (408, 504)


def usage_tokens(response: Any) -> Tokens:
    """``(input, output)`` tokens of a google-genai response; ``(None, None)`` when it cannot
    say. Thinking tokens bill as output but are not in ``candidates_token_count``: left out,
    every call of a thinking model would be understated."""
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    prompt = getattr(usage, "prompt_token_count", None)
    candidates = getattr(usage, "candidates_token_count", None) or 0
    thoughts = getattr(usage, "thoughts_token_count", None) or 0
    return prompt, (candidates + thoughts) or None


def _finish_reason(response: Any) -> str | None:
    """The first candidate's finish reason's name (``STOP``, ``MAX_TOKENS`` …), or ``None``."""
    candidates = getattr(response, "candidates", None) or []
    reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    if reason is None:
        return None
    return getattr(reason, "name", None) or str(reason)


def _outcome(exc: BaseException) -> str:
    """A failed request's outcome: only a deadline earns its own label."""
    if getattr(exc, "code", None) in _DEADLINE_CODES:
        return "timeout"
    if any(cls.__name__ == "TimeoutException" for cls in type(exc).__mro__):  # httpx's, unimported
        return "timeout"
    return "error"


def _function_calls(response: Any) -> list[tuple[str, dict[str, Any]]]:
    """The ``(name, arguments)`` the model asked for: the SDK's ``function_calls`` view, else
    the long way through the candidates. The arguments are not trusted here — the toolkit keeps
    only the declared ones."""
    direct = getattr(response, "function_calls", None)
    calls = list(direct) if direct else []
    if not calls:
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) or []
            calls += [part.function_call for part in parts if getattr(part, "function_call", None)]
    return [(str(call.name), dict(call.args or {})) for call in calls if getattr(call, "name", None)]


def _model_turn(response: Any, requested: Sequence[tuple[str, dict[str, Any]]], *, truncated: bool) -> Any:
    """The model's own turn, put back before its results: the response's content as emitted
    (thought signatures included), or — when the round asked for more calls than are answered —
    its first parts cut down to the answered calls, since Gemini wants one response per call and
    refuses a replayed call without its signature, which only the first of a batch carries
    (keksdose, gemini-3.5-flash-lite, 2026-10-09). Rebuilt from the names when the response
    carries no content (a test's fake)."""
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            continue
        if not truncated:
            return content
        kept: list[Any] = []
        answered = 0
        for part in parts:
            if getattr(part, "function_call", None) is not None:
                if answered >= len(requested):
                    continue
                answered += 1
            kept.append(part)
        return types.Content(role=getattr(content, "role", None) or "model", parts=kept)
    return types.Content(
        role="model", parts=[types.Part.from_function_call(name=name, args=args) for name, args in requested]
    )


def _parse_text(response: Any) -> Mapping[str, Any]:
    """The final turn's object; a bare sentence is kept as the answer (it SAID something),
    and anything else is ``{}`` — "could not answer" rather than a 500."""
    text = getattr(response, "text", None)
    if not text:
        return {}
    try:
        parsed = coerce_json_object(text)
    except json.JSONDecodeError:
        logger.info("the assistant's answer was not JSON — keeping the prose")
        return {"answer": text.strip(), "answered": True}
    return parsed if isinstance(parsed, dict) else {}


class GeminiAssistant:
    """:class:`~eifi1_server_kit.assistant.model.AssistantModel` on Gemini through Vertex AI.

    ``client`` is a ready ``google.genai.Client`` (a test's stub); without one it is built on
    the first call, ``genai.Client(vertexai=True, location=…, project=…)``. ``index_links`` and
    ``context_topics`` shape the prompt (:func:`~eifi1_server_kit.assistant.prompt.build_prompt`).
    """

    generative = True

    def __init__(
        self,
        corpus: HelpCorpus,
        prompts: AssistantPrompts,
        *,
        model: str,
        location: str,
        project: str | None = None,
        client: Any = None,
        max_output_tokens: int = 800,
        timeout_s: float = 30.0,
        thinking_budget: int | None = 0,
        tool_rounds: int = 2,
        calls_per_round: int = 3,
        context_topics: int = 5,
        index_links: bool = True,
        record: RecordCall | None = None,
        kind: str = "assistant",
    ) -> None:
        if not model:
            raise ValueError("GeminiAssistant needs the model id the app configures")
        self.corpus = corpus
        self.prompts = prompts
        self.model_name = model
        self.location = location
        self.project = project
        self._client = client
        self.max_output_tokens = max_output_tokens
        self.timeout_s = timeout_s
        self.thinking_budget = thinking_budget
        self.tool_rounds = max(1, tool_rounds)
        self.calls_per_round = max(1, calls_per_round)
        self.context_topics = context_topics
        self.index_links = index_links
        self.record = record
        self.kind = kind

    @property
    def _who(self) -> str:
        return f"Vertex Gemini ({self.model_name})"

    def client(self) -> Any:
        """The client, built on first use; a failure is an ``AssistantModelError``."""
        if self._client is None:
            options: dict[str, Any] = {"vertexai": True, "location": self.location}
            if self.project:
                options["project"] = self.project
            try:
                self._client = genai.Client(**options)
            except Exception as exc:
                raise AssistantModelError(f"Vertex AI client init failed: {exc}") from exc
        return self._client

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[Turn],
        locale: str,
        toolkit: Toolkit[Any] = NO_TOOLS,
    ) -> AssistantAnswer:
        """The answer — with tools only when the toolkit has some and the app wrote
        ``system_with_tools``; a granted toolkit is not used without that prompt."""
        note = no_data_note(toolkit.reason, locale, self.prompts.no_data_notes)
        prompt = build_prompt(
            self.corpus,
            question,
            history,
            locale,
            note=note,
            context_topics=self.context_topics,
            index_links=self.index_links,
        )
        if toolkit.enabled and self.prompts.system_with_tools:
            return await self._with_tools(prompt, toolkit, self.prompts.system_with_tools)
        return await self._plain(prompt)

    # -- the requests ------------------------------------------------------------------------

    def _config(self, system: str, *, json_reply: bool, tools: list[types.Tool] | None = None) -> Any:
        config: dict[str, Any] = {
            "system_instruction": system,
            "temperature": 0.0,
            "max_output_tokens": self.max_output_tokens,
        }
        if json_reply:
            config["response_mime_type"] = "application/json"
        if tools:
            config["tools"] = tools
        if self.thinking_budget is not None:
            config["thinking_config"] = types.ThinkingConfig(thinking_budget=self.thinking_budget)
        return types.GenerateContentConfig(**config)

    def _record(self, outcome: str, started: float, response: Any = None) -> Tokens:
        tokens = usage_tokens(response)
        if self.record is not None:
            self.record(
                ModelCall(
                    kind=self.kind,
                    provider="vertex",
                    model=self.model_name,
                    outcome=outcome,
                    duration_s=time.perf_counter() - started,
                    input_tokens=tokens[0],
                    output_tokens=tokens[1],
                )
            )
        return tokens

    async def _send(self, contents: list[Any], config: Any) -> tuple[Any, float]:
        """One timed ``generate_content``; a failure is recorded and raised as an
        ``AssistantModelError``. Returns the response and when it started."""
        started = time.perf_counter()
        try:
            call = self.client().aio.models.generate_content(model=self.model_name, contents=contents, config=config)
            response = await (asyncio.wait_for(call, self.timeout_s) if self.timeout_s else call)
        except AssistantModelError:
            raise
        except TimeoutError as exc:
            self._record("timeout", started)
            raise AssistantModelError(f"{self._who} request timed out after {self.timeout_s:.0f}s") from exc
        except Exception as exc:  # network, auth, quota: a domain error
            self._record(_outcome(exc), started)
            raise AssistantModelError(f"{self._who} request failed: {exc}") from exc
        return response, started

    async def _plain(self, prompt: str) -> AssistantAnswer:
        """The turn without tools: one JSON request, one metrics line on every path."""
        response, started = await self._send([prompt], self._config(self.prompts.system, json_reply=True))
        finish = _finish_reason(response)
        if finish == "MAX_TOKENS":
            # Our budget, not the model's fault: reported as such rather than as bad JSON.
            raise AssistantModelError(
                f"{self._who} hit max_output_tokens ({self.max_output_tokens}) — the response was truncated; "
                "raise the limit or lower the thinking budget",
                tokens=self._record("truncated", started, response),
            )
        text = getattr(response, "text", None)
        if not text:
            # A safety filter, or nothing emitted: billed all the same.
            raise AssistantModelError(
                f"{self._who} returned an empty response", tokens=self._record("empty", started, response)
            )
        try:
            parsed = coerce_json_object(text)
        except json.JSONDecodeError as exc:
            tokens = self._record("parse_error", started, response)
            logger.warning(
                "the assistant's answer was not JSON: %s (%d chars, finish_reason=%s)", exc, len(text), finish
            )
            raise AssistantModelError(f"{self._who} returned invalid JSON: {exc}", tokens=tokens) from exc
        if not isinstance(parsed, dict):
            tokens = self._record("parse_error", started, response)
            logger.warning("the assistant's answer was a JSON %s, not an object", type(parsed).__name__)
            raise AssistantModelError(f"{self._who} returned an unexpected payload", tokens=tokens)
        tokens = self._record("ok", started, response)
        return answer_from_reply(parsed, model=self.model_name, tokens=tokens, known_topic=self.corpus.ids.__contains__)

    async def _with_tools(self, prompt: str, toolkit: Toolkit[Any], system: str) -> AssistantAnswer:
        """The tool loop, capped at ``tool_rounds`` rounds of at most ``calls_per_round`` calls."""
        tools = [
            types.Tool(function_declarations=[types.FunctionDeclaration(**decl) for decl in toolkit.declarations()])
        ]
        contents: list[Any] = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        calls: list[dict[str, Any]] = []
        headlines: list[str] = []
        last_topic: str | None = None
        spent_in = spent_out = 0
        try:
            for turn in range(self.tool_rounds + 1):
                last = turn == self.tool_rounds
                response, started = await self._send(
                    contents, self._config(system, json_reply=False, tools=None if last else tools)
                )
                used_in, used_out = self._record("ok", started, response)
                spent_in += used_in or 0
                spent_out += used_out or 0
                requested = [] if last else _function_calls(response)
                if not requested:
                    answer = answer_from_reply(
                        _parse_text(response),
                        model=self.model_name,
                        tokens=(spent_in or None, spent_out or None),
                        known_topic=self.corpus.ids.__contains__,
                    )
                    if not calls:
                        return answer
                    # A figure with no source is the one thing an answer may not be: the tool
                    # already named the screen it read.
                    return replace(
                        answer, topic_id=answer.topic_id or last_topic, data_question=True, tool_calls=tuple(calls)
                    )
                # Capped BEFORE the model's turn goes back: one response per call it carries.
                answering = requested[: self.calls_per_round]
                contents.append(_model_turn(response, answering, truncated=len(answering) != len(requested)))
                parts = []
                for name, args in answering:
                    outcome = await toolkit.run(name, args)
                    calls.append(outcome.as_log())
                    if outcome.ok and outcome.topic_id:
                        last_topic = outcome.topic_id
                    if outcome.ok and outcome.headline and outcome.headline not in headlines:
                        headlines.append(outcome.headline)
                    parts.append(types.Part.from_function_response(name=name, response=dict(outcome.payload)))
                contents.append(types.Content(role="user", parts=parts))
        except Exception as exc:
            spent: Tokens = (spent_in or None, spent_out or None)
            if not calls:
                if spent == (None, None):
                    raise
                raise AssistantModelError(str(exc), tokens=spent) from exc
            raise ToolsRanError(
                str(exc), tool_calls=calls, headlines=headlines, topic_id=last_topic, tokens=spent
            ) from exc
        raise AssertionError("unreachable: the last round is sent without tools")  # pragma: no cover
