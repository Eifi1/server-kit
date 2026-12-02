"""The model port answered from the corpus alone: help answers, refusals, and its tool path."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from eifi1_server_kit.assistant import (
    CORPUS_MODEL,
    AssistantTexts,
    CorpusAssistant,
    DataAccess,
    Toolkit,
    ToolSpec,
    first_chars,
    first_sentences,
)
from tests.assistant.corpus_document import corpus

DATA = re.compile(r"how much|balance|kontostand", re.I)


def is_data_question(question: str) -> bool:
    return bool(DATA.search(question))


async def balances(context: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {"headline": f"Your balance in {context} is 40."}


async def failing(context: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
    raise RuntimeError("down")


async def silent(context: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
    return {}


def toolkit(run: Any = balances) -> Toolkit[str]:
    spec = ToolSpec[str](name="account_balances", description="", parameters={}, topic_id="page.accounts", run=run)
    return Toolkit.granted([spec], DataAccess(True), "Home")


async def test_a_question_about_the_app_is_answered_with_the_best_relevant_topic() -> None:
    model = CorpusAssistant(corpus())
    assert (model.model_name, model.generative) == (CORPUS_MODEL, False)
    answer = await model.answer(question="how do I turn on 2fa", history=[], locale="en")
    assert answer.topic_id == "setting.twofactor" and answer.answered
    assert answer.text.startswith("Turn on 2FA") and answer.model == "corpus-search"
    assert not answer.data_question and answer.tool_calls == ()


async def test_nothing_relevant_is_an_honest_dont_know() -> None:
    model = CorpusAssistant(corpus())
    nothing = await model.answer(question="zebra", history=[], locale="de-CH")
    assert nothing.text == "Dazu finde ich nichts in der App-Hilfe." and not nothing.answered
    assert nothing.topic_id is None
    # A hit on common words alone is passed over when the question has a distinctive one…
    assert model.best_relevant("receipts", corpus().search("your money", "en"), "en") is None
    # …and taken when it has none to test.
    assert model.best_relevant("your money", corpus().search("your money", "en"), "en") is not None
    assert model.best_relevant("x", [], "en") is None


async def test_the_excerpt_is_the_apps_choice() -> None:
    model = CorpusAssistant(corpus(), excerpt=first_sentences(1))
    answer = await model.answer(question="what is ready to assign", history=[], locale="en")
    assert answer.text.endswith(".") and answer.text.count(". ") == 0
    topic = corpus().topic("page.budget", "en")
    assert topic is not None
    assert first_chars(10)(topic) == "Ready to A"
    assert first_sentences()(topic.__class__(id="x", kind="page", route="/", title="Title", body="")) == "Title"


async def test_without_a_data_rule_no_question_is_a_data_question() -> None:
    answer = await CorpusAssistant(corpus()).answer(question="what is my balance", history=[], locale="en")
    assert not answer.data_question


async def test_a_data_question_without_tools_is_refused_with_the_screen() -> None:
    texts = AssistantTexts(refusals={"opted_out": {"en": "You have not allowed it."}})
    model = CorpusAssistant(corpus(), texts=texts, is_data_question=is_data_question)
    answer = await model.answer(
        question="what is my accounts balance", history=[], locale="en", toolkit=Toolkit(reason="opted_out")
    )
    assert answer.text == "You have not allowed it. That number lives on “Accounts”."
    assert answer.topic_id == "page.accounts" and answer.data_question and answer.answered
    unknown = await model.answer(question="how much zebra", history=[], locale="de")
    assert unknown.text == "Ich kann Ihre Daten nicht sehen. Ich weiss leider nicht, wo diese Zahl steht."
    assert unknown.topic_id is None and not unknown.answered


async def test_a_data_question_with_tools_runs_the_picked_one() -> None:
    model = CorpusAssistant(corpus(), is_data_question=is_data_question, pick_tool=lambda q: "account_balances")
    answer = await model.answer(question="what is my balance", history=[], locale="en", toolkit=toolkit())
    assert answer.text == "Your balance in Home is 40." and answer.topic_id == "page.accounts"
    assert answer.data_question and answer.answered
    assert answer.tool_calls == (
        {"name": "account_balances", "arguments": {}, "ok": True, "topic_id": "page.accounts"},
    )
    failed = await model.answer(question="balance", history=[], locale="en", toolkit=toolkit(failing))
    assert failed.text == "I couldn't look that up just now." and not failed.answered
    assert failed.tool_calls[0]["ok"] is False
    empty = await model.answer(question="balance", history=[], locale="en", toolkit=toolkit(silent))
    assert empty.text == "" and not empty.answered
    # Tools granted but no picker: the refusal path.
    refused = await CorpusAssistant(corpus(), is_data_question=is_data_question).answer(
        question="balance", history=[], locale="en", toolkit=toolkit()
    )
    assert refused.tool_calls == () and refused.data_question
