"""The Gemini adapter against google-genai's own types, through a stub client: no network."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from google import genai
from google.genai import types

from eifi1_server_kit.assistant import (
    AssistantModelError,
    AssistantPrompts,
    DataAccess,
    ModelCall,
    Toolkit,
    ToolSpec,
    ToolsRanError,
    Turn,
)
from eifi1_server_kit.assistant import gemini as gemini_module
from eifi1_server_kit.assistant.gemini import GeminiAssistant, usage_tokens
from tests.assistant.corpus_document import corpus

PROMPTS = AssistantPrompts(
    system="You are the help assistant. Reply with JSON.",
    system_with_tools="You are the help assistant, with functions.",
    no_data_notes={"opted_out": {"en": "They have not allowed it."}},
)


def usage(prompt: int | None = 100, output: int | None = 20, thoughts: int | None = None) -> Any:
    return types.GenerateContentResponseUsageMetadata(
        prompt_token_count=prompt, candidates_token_count=output, thoughts_token_count=thoughts
    )


def reply(text: str | None, *, finish: types.FinishReason = types.FinishReason.STOP, tokens: Any = None) -> Any:
    parts = [types.Part(text=text)] if text is not None else []
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)],
        usage_metadata=tokens if tokens is not None else usage(),
    )


def calling(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> Any:
    parts = [types.Part.from_function_call(name=name, args=args) for name, args in calls]
    if text is not None:
        parts.insert(0, types.Part(text=text))
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=types.FinishReason.STOP)
        ],
        usage_metadata=usage(50, 10),
    )


class Models:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.requests: list[dict[str, Any]] = []

    async def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.requests.append({"model": model, "contents": list(contents), "config": config})
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return await step()
        return step


def stub(*steps: Any) -> Any:
    return SimpleNamespace(aio=SimpleNamespace(models=Models(list(steps))))


def adapter(client: Any, **options: Any) -> tuple[GeminiAssistant, list[ModelCall]]:
    recorded: list[ModelCall] = []
    values: dict[str, Any] = {"model": "gemini-test", "location": "eu", "client": client, "record": recorded.append}
    values.update(options)
    return GeminiAssistant(corpus(), PROMPTS, **values), recorded


# --- the turn without tools -----------------------------------------------------------------


async def test_a_turn_without_tools_is_one_json_request() -> None:
    client = stub(
        reply(
            '{"answer": "Open Security.", "topic_id": "setting.twofactor", "answered": true}', tokens=usage(900, 30, 12)
        )
    )
    model, recorded = adapter(client)
    assert (model.model_name, model.generative) == ("gemini-test", True)
    answer = await model.answer(question="how do I turn on 2fa", history=[Turn("user", "hi")], locale="en")
    assert (answer.text, answer.topic_id, answer.answered, answer.model) == (
        "Open Security.",
        "setting.twofactor",
        True,
        "gemini-test",
    )
    assert (answer.input_tokens, answer.output_tokens) == (900, 42)
    request = client.aio.models.requests[0]
    assert request["model"] == "gemini-test" and len(request["contents"]) == 1
    assert (
        request["contents"][0].startswith("HELP TOPICS (id | title | screen)") and "User: hi" in request["contents"][0]
    )
    config = request["config"]
    assert config.system_instruction == PROMPTS.system and config.response_mime_type == "application/json"
    assert (config.temperature, config.max_output_tokens, config.tools) == (0.0, 800, None)
    assert config.thinking_config.thinking_budget == 0
    assert [(c.kind, c.provider, c.model, c.outcome, c.input_tokens, c.output_tokens) for c in recorded] == [
        ("assistant", "vertex", "gemini-test", "ok", 900, 42)
    ]


async def test_the_reason_reaches_the_prompt_and_a_dreamt_topic_dies() -> None:
    client = stub(reply('{"answer": "No.", "topic_id": "page.dreamt"}'))
    model, _ = adapter(client, thinking_budget=None, timeout_s=0, index_links=False, record=None)
    answer = await model.answer(question="balance", history=[], locale="en", toolkit=Toolkit(reason="opted_out"))
    assert answer.topic_id is None and answer.answered
    prompt = client.aio.models.requests[0]["contents"][0]
    assert "They have not allowed it." in prompt and prompt.startswith("HELP TOPICS (id | title)\n")
    assert client.aio.models.requests[0]["config"].thinking_config is None


@pytest.mark.parametrize(
    ("response", "outcome", "message"),
    [
        (reply('{"answer": "x"', finish=types.FinishReason.MAX_TOKENS), "truncated", "hit max_output_tokens \\(800\\)"),
        (reply(None, finish=types.FinishReason.SAFETY), "empty", "returned an empty response"),
        (reply("the answer is somewhere"), "parse_error", "returned invalid JSON"),
        (reply("[1, 2]"), "parse_error", "returned an unexpected payload"),
    ],
)
async def test_an_unusable_reply_is_an_error_with_its_tokens(response: Any, outcome: str, message: str) -> None:
    model, recorded = adapter(stub(response))
    with pytest.raises(AssistantModelError, match=message) as failed:
        await model.answer(question="hi", history=[], locale="en")
    assert failed.value.tokens == (100, 20)
    assert [call.outcome for call in recorded] == [outcome]
    assert str(failed.value).startswith("Vertex Gemini (gemini-test)")


async def test_the_parse_warning_never_quotes_the_reply(caplog: pytest.LogCaptureFixture) -> None:
    model, _ = adapter(stub(reply("my IBAN is CH93 and my question")))
    with caplog.at_level(logging.WARNING), pytest.raises(AssistantModelError):
        await model.answer(question="hi", history=[], locale="en")
    assert "not JSON" in caplog.text and "IBAN" not in caplog.text


class TimeoutException(Exception):  # noqa: N818 — httpx's name, which the adapter reads
    pass


class ServerDeadlineError(Exception):
    code = 504


@pytest.mark.parametrize(
    ("raised", "outcome"),
    [
        (ServerDeadlineError("deadline"), "timeout"),
        (TimeoutException("read"), "timeout"),
        (PermissionError("403"), "error"),
    ],
)
async def test_a_failed_request_is_recorded_without_tokens(raised: Exception, outcome: str) -> None:
    model, recorded = adapter(stub(raised))
    with pytest.raises(AssistantModelError, match="request failed") as failed:
        await model.answer(question="hi", history=[], locale="en")
    assert failed.value.tokens == (None, None)
    assert [(c.outcome, c.input_tokens) for c in recorded] == [(outcome, None)]


async def test_the_deadline_is_the_adapters_own() -> None:
    async def never() -> Any:
        await asyncio.sleep(5)

    model, recorded = adapter(stub(never), timeout_s=0.01)
    with pytest.raises(AssistantModelError, match="timed out after 0s"):
        await model.answer(question="hi", history=[], locale="en")
    assert [c.outcome for c in recorded] == ["timeout"]


async def test_the_client_is_built_once_keyless(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[dict[str, Any]] = []

    def client(**options: Any) -> Any:
        built.append(options)
        return stub(reply('{"answer": "a"}'), reply('{"answer": "b"}'))

    monkeypatch.setattr(genai, "Client", client)
    model, _ = adapter(None, project="proj")
    await model.answer(question="hi", history=[], locale="en")
    await model.answer(question="hi", history=[], locale="en")
    assert built == [{"vertexai": True, "location": "eu", "project": "proj"}]
    adapter(None)[0].client()
    assert built[-1] == {"vertexai": True, "location": "eu"}

    def broken(**options: Any) -> Any:
        raise RuntimeError("no credentials")

    monkeypatch.setattr(genai, "Client", broken)
    model, recorded = adapter(None)
    with pytest.raises(AssistantModelError, match="client init failed: no credentials"):
        await model.answer(question="hi", history=[], locale="en")
    assert recorded == []


def test_the_model_is_the_apps_to_name() -> None:
    with pytest.raises(ValueError, match="model id"):
        GeminiAssistant(corpus(), PROMPTS, model="", location="eu")


# --- the turn with tools ---------------------------------------------------------------------


async def spend(context: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {"headline": f"You spent 40 in {context}.", "total": 40}


async def balances(context: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {"headline": "You have 900.", "accounts": 2}


def toolkit(**options: Any) -> Toolkit[str]:
    specs = [
        ToolSpec[str](
            name="spend_by_category",
            description="Spending per category.",
            parameters={"type": "object", "properties": {"limit": {"type": "integer"}}, "required": []},
            topic_id="report.spending",
            run=spend,
        ),
        ToolSpec[str](
            name="account_balances", description="Balances.", parameters={}, topic_id="page.accounts", run=balances
        ),
    ]
    return Toolkit.granted(specs, DataAccess(True), "Home", **options)


async def test_the_tool_loop_runs_the_calls_and_answers_from_them() -> None:
    client = stub(
        calling(("spend_by_category", {"limit": 3, "budget_id": 9}), ("account_balances", {})),
        reply('{"answer": "You spent 40 and have 900.", "data_question": true}', tokens=usage(300, 40)),
    )
    model, recorded = adapter(client)
    answer = await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert answer.text == "You spent 40 and have 900." and answer.data_question
    # The model named no screen: the last tool's.
    assert answer.topic_id == "page.accounts"
    assert [call["name"] for call in answer.tool_calls] == ["spend_by_category", "account_balances"]
    assert answer.tool_calls[0]["arguments"] == {"limit": 3}
    assert (answer.input_tokens, answer.output_tokens) == (350, 50)
    first, second = client.aio.models.requests
    assert first["config"].system_instruction == PROMPTS.system_with_tools
    assert first["config"].response_mime_type is None
    declared = first["config"].tools[0].function_declarations
    assert [d.name for d in declared] == ["spend_by_category", "account_balances"]
    assert second["config"].tools is not None  # two rounds may call tools; a third would not
    model_turn, results = second["contents"][1], second["contents"][2]
    assert [p.function_call.name for p in model_turn.parts] == ["spend_by_category", "account_balances"]
    assert [p.function_response.response for p in results.parts] == [
        {"headline": "You spent 40 in Home.", "total": 40},
        {"headline": "You have 900.", "accounts": 2},
    ]
    assert [c.outcome for c in recorded] == ["ok", "ok"]


async def test_a_round_is_cut_to_its_calls_and_the_last_runs_without_tools() -> None:
    client = stub(
        calling(("spend_by_category", {}), ("account_balances", {}), ("spend_by_category", {}), text="Thinking."),
        calling(("account_balances", {})),
        reply('{"answer": "Done.", "topic_id": "report.spending"}'),
    )
    model, _ = adapter(client, calls_per_round=1, tool_rounds=2)
    answer = await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert answer.topic_id == "report.spending" and len(answer.tool_calls) == 2
    kept = client.aio.models.requests[1]["contents"][1]
    assert [p.text or p.function_call.name for p in kept.parts] == ["Thinking.", "spend_by_category"]


async def test_a_model_that_keeps_calling_answers_from_what_it_has() -> None:
    client = stub(calling(("account_balances", {})), calling(("account_balances", {})))
    model, _ = adapter(client, tool_rounds=1)
    answer = await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert answer.text == "" and not answer.answered and answer.topic_id == "page.accounts"
    assert client.aio.models.requests[1]["config"].tools is None  # the last round: answer from what you have
    assert len(answer.tool_calls) == 1


async def test_prose_instead_of_the_object_is_kept() -> None:
    model, _ = adapter(stub(reply("You have 900 in two accounts.")))
    answer = await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert answer.text == "You have 900 in two accounts." and answer.answered and answer.tool_calls == ()
    model, _ = adapter(stub(reply("[1]")))
    assert (await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())).text == ""


async def test_without_a_tools_prompt_a_granted_toolkit_is_not_used() -> None:
    client = stub(reply('{"answer": "x"}'))
    model = GeminiAssistant(corpus(), AssistantPrompts(system="S"), model="m", location="eu", client=client)
    await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert client.aio.models.requests[0]["config"].tools is None


async def test_a_failure_after_tools_ran_carries_them() -> None:
    client = stub(calling(("spend_by_category", {})), RuntimeError("quota"))
    model, recorded = adapter(client)
    with pytest.raises(ToolsRanError) as failed:
        await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert failed.value.headlines == ("You spent 40 in Home.",) and failed.value.topic_id == "report.spending"
    assert [c["name"] for c in failed.value.tool_calls] == ["spend_by_category"]
    assert failed.value.tokens == (50, 10)
    assert [c.outcome for c in recorded] == ["ok", "error"]


async def test_a_failure_before_any_tool_keeps_the_billed_rounds() -> None:
    model, _ = adapter(stub(RuntimeError("down")))
    with pytest.raises(AssistantModelError, match="request failed: down") as failed:
        await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert failed.value.tokens == (None, None)

    # A round billed, then a reply nobody can read: its tokens ride out, though no tool ran.
    unreadable = SimpleNamespace(
        function_calls=[SimpleNamespace(name="spend_by_category", args=5)], usage_metadata=usage(50, 10)
    )
    model, _ = adapter(stub(unreadable))
    with pytest.raises(AssistantModelError) as failed:
        await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert not isinstance(failed.value, ToolsRanError) and failed.value.tokens == (50, 10)


# --- reading responses defensively -------------------------------------------------------------


def test_usage_and_finish_reason_are_read_defensively() -> None:
    assert usage_tokens(SimpleNamespace()) == (None, None)
    assert usage_tokens(SimpleNamespace(usage_metadata=SimpleNamespace(prompt_token_count=5))) == (5, None)
    assert gemini_module._finish_reason(SimpleNamespace(candidates=[])) is None
    assert gemini_module._finish_reason(SimpleNamespace(candidates=[SimpleNamespace(finish_reason=None)])) is None
    assert gemini_module._finish_reason(SimpleNamespace(candidates=[SimpleNamespace(finish_reason="STOP")])) == "STOP"


def test_calls_are_read_the_long_way_and_a_turn_rebuilt_from_names() -> None:
    call = SimpleNamespace(name="account_balances", args=None)
    response = SimpleNamespace(
        candidates=[
            SimpleNamespace(content=None),
            SimpleNamespace(
                content=SimpleNamespace(parts=[SimpleNamespace(function_call=call), SimpleNamespace(text="x")])
            ),
        ]
    )
    assert gemini_module._function_calls(response) == [("account_balances", {})]
    assert gemini_module._function_calls(SimpleNamespace(function_calls=[SimpleNamespace(name=None)])) == []
    rebuilt = gemini_module._model_turn(SimpleNamespace(candidates=None), [("a", {"x": 1})], truncated=False)
    assert rebuilt.role == "model" and rebuilt.parts[0].function_call.name == "a"
    roleless = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role=None, parts=[SimpleNamespace(function_call=call)]))]
    )
    assert gemini_module._model_turn(roleless, [("account_balances", {})], truncated=True).role == "model"


def test_the_module_names_its_extra_without_google_genai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.assistant.gemini", raising=False)
    monkeypatch.setitem(sys.modules, "google.genai", None)
    with pytest.raises(
        ImportError,
        match=r"assistant.gemini needs google-genai: install the kit with its gemini extra, eifi1-server-kit\[gemini\]",
    ):
        importlib.import_module("eifi1_server_kit.assistant.gemini")


async def test_a_repeated_headline_counts_once_and_a_failed_call_names_no_screen() -> None:
    client = stub(
        calling(("spend_by_category", {}), ("spend_by_category", {}), ("dreamt_tool", {})),
        RuntimeError("gone"),
    )
    model, _ = adapter(client)
    with pytest.raises(ToolsRanError) as failed:
        await model.answer(question="how much", history=[], locale="en", toolkit=toolkit())
    assert failed.value.headlines == ("You spent 40 in Home.",) and failed.value.topic_id == "report.spending"
    assert [c["ok"] for c in failed.value.tool_calls] == [True, True, False]


def test_a_candidate_without_parts_is_passed_over() -> None:
    empty = SimpleNamespace(content=SimpleNamespace(parts=[]))
    full = SimpleNamespace(content=SimpleNamespace(role="model", parts=[SimpleNamespace(text="x")]))
    response = SimpleNamespace(candidates=[empty, full])
    assert gemini_module._model_turn(response, [], truncated=False) is full.content
