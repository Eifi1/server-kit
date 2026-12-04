"""The assistant service over the in-memory ports: gates, turns, fallbacks, the ledger, the wire."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from eifi1_server_kit.assistant import (
    UNAVAILABLE_MODEL,
    AssistantAnswer,
    AssistantError,
    AssistantLimits,
    AssistantLink,
    AssistantMessageOut,
    AssistantModelError,
    AssistantService,
    AssistantStatus,
    AssistantStatusBase,
    AssistantUser,
    AssistantWire,
    CorpusAssistant,
    DataAccess,
    Toolkit,
    ToolsRanError,
    Turn,
    UsageEntry,
    delete_expired_conversations,
    transcript_for,
)
from eifi1_server_kit.assistant.testing import InMemoryAssistantStore, MemoryMessage, ScriptedAssistant
from tests.assistant.corpus_document import corpus

NOW = datetime(2026, 12, 2, 15, 30, tzinfo=UTC)
ADA = AssistantUser(id=1)
DEMO = AssistantUser(id=9, is_demo=True)


def make(
    model: Any = None,
    *,
    store: InMemoryAssistantStore | None = None,
    enabled: bool = True,
    now: Callable[[], datetime] = lambda: NOW,
    **limits: Any,
) -> tuple[AssistantService, InMemoryAssistantStore, Any]:
    store = store or InMemoryAssistantStore(demo_users=[9, 10])
    model = model or ScriptedAssistant()
    service = AssistantService(
        store, store, model, corpus(), enabled=enabled, limits=AssistantLimits(**limits), now=now
    )
    return service, store, model


def entry(user_id: int, at: datetime = NOW, *, ran_tools: bool = False) -> UsageEntry:
    return UsageEntry(user_id=user_id, created_at=at, model="m", input_tokens=1, output_tokens=1, ran_tools=ran_tools)


# --- the gates ----------------------------------------------------------------------------------


async def test_the_status_hides_the_feature_while_off_or_refused_for_the_demo() -> None:
    service, _, _ = make(enabled=False)
    assert await service.status(ADA) == AssistantStatus(enabled=False, remaining=0, limit=40, ai=True)
    service, _, _ = make(allow_demo=False)
    assert await service.status(DEMO) == AssistantStatus(enabled=False, remaining=0, limit=5, ai=True)
    service, _, _ = make(CorpusAssistant(corpus()))
    assert await service.status(ADA) == AssistantStatus(enabled=True, remaining=40, limit=40, ai=False)


async def test_the_status_carries_the_apps_own_fields() -> None:
    class KeksdoseStatus(AssistantStatus):
        data_opt_in: bool = False

    store = InMemoryAssistantStore()
    service = AssistantService(
        store, store, ScriptedAssistant(), corpus(), wire=AssistantWire(status=KeksdoseStatus), now=lambda: NOW
    )
    status = await service.status(ADA, data_opt_in=True)
    assert isinstance(status, KeksdoseStatus) and status.data_opt_in


async def test_a_status_without_ai_is_answered_without_it() -> None:
    """0.35: keksdose's status never had ``ai``; built on :class:`AssistantStatusBase`, it is
    answered without one, on and off alike."""

    class KeksdoseStatus(AssistantStatusBase):
        data_opt_in: bool = False

    store = InMemoryAssistantStore()
    for enabled in (True, False):
        service = AssistantService(
            store,
            store,
            ScriptedAssistant(),
            corpus(),
            enabled=enabled,
            wire=AssistantWire(status=KeksdoseStatus),
            now=lambda: NOW,
        )
        status = await service.status(ADA, data_opt_in=True)
        assert status.model_dump() == {"enabled": enabled, "remaining": 40 * enabled, "limit": 40, "data_opt_in": True}


def test_offered_is_what_the_status_answers_as_enabled() -> None:
    """0.35: the rule an app's ``status_extra`` asks instead of repeating it."""
    assert make()[0].offered(ADA) and make()[0].offered(DEMO)
    assert not make(enabled=False)[0].offered(ADA)
    refused, _, _ = make(allow_demo=False)
    assert refused.offered(ADA) and not refused.offered(DEMO)


async def test_remaining_counts_today_under_every_ceiling() -> None:
    service, store, _ = make()
    store.entries += [entry(1), entry(1), entry(1, NOW - timedelta(days=1)), entry(2)]
    assert await service.used_today(1) == 2
    assert await service.remaining(ADA) == 38
    store.entries += [entry(9), entry(10), entry(10)]
    assert await service.remaining(DEMO) == 4
    service, store, _ = make(demo_total=3)
    store.entries += [entry(9), entry(10), entry(10)]
    assert await service.demo_used_today() == 3
    assert await service.remaining(DEMO) == 0
    # 0 is no ceiling: unbounded is -1, and the demo population still binds.
    service, store, _ = make(daily=0, demo_daily=0, demo_total=10)
    assert await service.remaining(ADA) == -1
    assert await service.remaining(DEMO) == 10
    service, _, _ = make(demo_total=0)
    assert await service.remaining(DEMO) == 5


async def test_the_data_ceiling_counts_only_turns_that_ran_tools() -> None:
    service, store, _ = make()
    store.entries += [entry(1, ran_tools=True), entry(1), entry(1, NOW - timedelta(hours=16), ran_tools=True)]
    assert await service.data_used_today(1) == 1


async def test_every_read_refuses_while_off() -> None:
    service, _, _ = make(enabled=False)
    for call in (service.threads(ADA), service.thread(ADA, uuid4()), service.delete_thread(ADA, uuid4())):
        with pytest.raises(AssistantError) as refused:
            await call
        assert refused.value.code == "assistant_disabled"
    with pytest.raises(AssistantError, match="not available"):
        await service.ask(ADA, question="hi", locale="en")


async def test_ask_refuses_in_order() -> None:
    service, store, _ = make(daily=2, demo_daily=1, demo_total=2, allow_demo=True)
    with pytest.raises(AssistantError) as refused:
        await service.ask(ADA, question="hi", locale="en", thread_id=uuid4())
    assert refused.value.code == "assistant_not_found"
    with pytest.raises(AssistantError) as refused:
        await service.ask(ADA, question="   ", locale="en")
    assert refused.value.code == "assistant_empty_question" and refused.value.status_code == 400
    store.entries += [entry(1), entry(1)]
    with pytest.raises(AssistantError) as refused:
        await service.ask(ADA, question="hi", locale="en")
    assert (refused.value.code, refused.value.extra) == ("assistant_quota", {"limit": 2})
    store.entries += [entry(10), entry(10)]
    with pytest.raises(AssistantError) as refused:
        await service.ask(DEMO, question="hi", locale="en")
    assert (refused.value.code, refused.value.extra) == ("assistant_quota", {"limit": 2})
    service, _, _ = make(allow_demo=False)
    with pytest.raises(AssistantError) as refused:
        await service.ask(DEMO, question="hi", locale="en")
    assert refused.value.code == "assistant_demo_refused" and refused.value.status_code == 403
    assert service.store.threads_by_id == {}  # type: ignore[attr-defined]


# --- the turn ---------------------------------------------------------------------------------


async def test_a_question_opens_a_conversation_and_stores_both_turns_and_the_cost() -> None:
    answer = AssistantAnswer(
        text="Open Security.", topic_id="setting.twofactor", model="gemini-x", input_tokens=900, output_tokens=40
    )
    service, store, model = make(ScriptedAssistant(script=[answer]))
    question = "  " + "How do I turn on 2fa? " * 30
    result = await service.ask(ADA, question=question, locale="de-CH")
    thread = result.thread
    assert len(thread.subject) == 120 and thread.subject.startswith("How do I turn on 2fa?")
    assert thread.created_at == thread.last_message_at == NOW
    assert result.question.role == "USER" and len(result.question.body) == 500
    assert (result.answer.role, result.answer.body, result.answer.topic_id) == (
        "ASSISTANT",
        "Open Security.",
        "setting.twofactor",
    )
    assert isinstance(result.answer, MemoryMessage) and result.answer.tool_calls is None
    assert (result.answer.model, result.answer.input_tokens) == ("gemini-x", 900)
    assert model.calls[0].history == () and model.calls[0].locale == "de-CH"
    assert store.entries == [
        UsageEntry(user_id=1, created_at=NOW, model="gemini-x", input_tokens=900, output_tokens=40, ran_tools=False)
    ]


async def test_a_conversation_continues_with_its_last_turns_as_history() -> None:
    service, store, model = make(history_turns=3)
    first = await service.ask(ADA, question="one", locale="en")
    await service.ask(ADA, question="two", locale="en", thread_id=first.thread.id)
    store.messages_by_thread[first.thread.id][0].role = "user"  # kastlan's lowercase rows read alike
    await service.ask(ADA, question="three", locale="en", thread_id=first.thread.id)
    assert model.calls[2].history == (
        Turn("assistant", "An answer."),
        Turn("user", "two"),
        Turn("assistant", "An answer."),
    )
    service, _, model = make(history_turns=0)
    first = await service.ask(ADA, question="one", locale="en")
    await service.ask(ADA, question="two", locale="en", thread_id=first.thread.id)
    assert model.calls[1].history == ()


async def test_the_toolkit_reaches_the_model_and_what_ran_is_stored() -> None:
    calls = ({"name": "spend", "arguments": {}, "ok": True, "topic_id": "report.spending"},)
    answer = AssistantAnswer(text="You spent 40.", data_question=True, model="m", tool_calls=calls)
    service, store, model = make(ScriptedAssistant(script=[answer]))
    toolkit: Toolkit[str] = Toolkit.granted([], DataAccess(False, "sealed"), "ctx")
    result = await service.ask(ADA, question="how much", locale="en", toolkit=toolkit)
    assert model.calls[0].toolkit is toolkit
    assert result.answer.tool_calls == calls and store.entries[0].ran_tools
    out = service.message_out(result.answer, "en")
    assert out.used_data and out.tools_used == ["spend"] and out.data_question


async def test_an_empty_answer_is_never_stored_as_one() -> None:
    service, _, _ = make(ScriptedAssistant(script=[AssistantAnswer(text="  ", model="")]))
    result = await service.ask(ADA, question="hi", locale="en")
    assert result.answer.body == "I can't find anything about that in the app's help." and not result.answer.answered
    assert service.ledger.entries[0].model is None  # type: ignore[attr-defined]


async def test_an_app_that_stored_empty_answers_keeps_doing_so() -> None:
    """keksdose's: ``fill_empty_answers=False`` stores the answer as the model gave it."""
    store = InMemoryAssistantStore()
    model = ScriptedAssistant(script=[AssistantAnswer(text="", model="m")])
    service = AssistantService(store, store, model, corpus(), now=lambda: NOW, fill_empty_answers=False)
    result = await service.ask(ADA, question="hi", locale="en")
    assert (result.answer.body, result.answer.answered) == ("", True)


async def test_uncoded_refusals_keep_their_code_for_the_app() -> None:
    store = InMemoryAssistantStore(demo_users=[9])
    service = AssistantService(store, store, ScriptedAssistant(), corpus(), now=lambda: NOW, coded_refusals=False)
    with pytest.raises(AssistantError) as refused:
        await service.ask(ADA, question=" ", locale="en")
    assert (refused.value.code, refused.value.coded, refused.value.status_code) == (
        "assistant_empty_question",
        False,
        400,
    )
    assert AssistantError("assistant_not_found").coded is True


async def test_a_failing_model_answers_from_the_corpus_with_the_tokens_it_was_billed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "the user's question is in here"
    service, store, _ = make(
        ScriptedAssistant(script=[AssistantModelError(secret, tokens=(800, 12))], model_name="flash")
    )
    with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.assistant"):
        result = await service.ask(ADA, question="how do I turn on 2fa", locale="en")
    assert result.answer.body == (
        "The assistant is unreachable right now. “Two-factor authentication” looks like the closest match to your question."
    )
    assert (result.answer.topic_id, result.answer.answered) == ("setting.twofactor", False)
    assert isinstance(result.answer, MemoryMessage) and result.answer.model == UNAVAILABLE_MODEL
    assert (result.answer.input_tokens, result.answer.output_tokens) == (800, 12)
    # Priced at the port's model, which the failed call ran on.
    assert store.entries[0].model == "flash"
    assert "AssistantModelError" in caplog.text and secret not in caplog.text


async def test_an_app_that_only_counted_model_failures_logs_none(caplog: pytest.LogCaptureFixture) -> None:
    """0.35, ``log_model_failures=False``: keksdose recorded a failed call's metric and wrote no
    line; the turn still answers from the corpus."""
    store = InMemoryAssistantStore()
    model = ScriptedAssistant(script=[RuntimeError("boom")])
    service = AssistantService(store, store, model, corpus(), now=lambda: NOW, log_model_failures=False)
    with caplog.at_level(logging.DEBUG, logger="eifi1_server_kit.assistant"):
        result = await service.ask(ADA, question="how do I turn on 2fa", locale="en")
    assert result.answer.topic_id == "setting.twofactor" and not result.answer.answered
    assert caplog.records == []


async def test_any_failure_degrades_and_no_hit_is_an_apology() -> None:
    service, _, _ = make(ScriptedAssistant(script=[RuntimeError("boom")]))
    result = await service.ask(ADA, question="zebra", locale="it")
    assert result.answer.body == "L’assistente al momento non è raggiungibile — riprovi tra poco."
    assert isinstance(result.answer, MemoryMessage) and result.answer.input_tokens is None


async def test_a_failure_after_tools_ran_keeps_what_they_found() -> None:
    calls = ({"name": "spend", "arguments": {}, "ok": True, "topic_id": "report.spending"},)
    ran = ToolsRanError(
        "late", tool_calls=calls, headlines=["You spent 40.", "In July."], topic_id="report.spending", tokens=(5, 6)
    )
    service, store, _ = make(ScriptedAssistant(script=[ran]))
    result = await service.ask(ADA, question="how much", locale="en")
    assert (
        result.answer.body
        == "The assistant is unreachable right now, but it had already found this: You spent 40. In July."
    )
    assert (result.answer.topic_id, result.answer.data_question, result.answer.answered) == (
        "report.spending",
        True,
        True,
    )
    assert result.answer.tool_calls == calls and store.entries[0].ran_tools
    nothing = ToolsRanError("late", tool_calls=calls, headlines=[], topic_id=None)
    service, store, _ = make(ScriptedAssistant(script=[nothing]))
    result = await service.ask(ADA, question="zebra", locale="en")
    assert result.answer.body.startswith("The assistant is unreachable right now —")
    assert result.answer.data_question and result.answer.tool_calls == calls and store.entries[0].ran_tools


# --- the conversations and the wire -------------------------------------------------------------


async def test_conversations_are_the_callers_own() -> None:
    service, store, _ = make(threads_listed=1)
    first = await service.ask(ADA, question="one", locale="en")
    clock = [NOW + timedelta(minutes=5)]
    service.now = lambda: clock[0]
    second = await service.ask(ADA, question="two", locale="en")
    await service.ask(AssistantUser(id=2), question="theirs", locale="en")
    assert [t.id for t in await service.threads(ADA)] == [second.thread.id]
    with pytest.raises(AssistantError, match="Conversation not found"):
        await service.thread(AssistantUser(id=2), first.thread.id)
    assert [m.body for m in await service.messages(first.thread)] == ["one", "An answer."]
    await service.delete_thread(ADA, first.thread.id)
    assert first.thread.id not in store.threads_by_id
    assert len(store.entries) == 3  # the ledger keeps what it cost


async def test_the_wire_resolves_links_for_the_readers_roles() -> None:
    service, _, _ = make()
    link = service.link_for("tour.budget", "de-CH")
    assert link is not None and (link.title, link.route, link.tour_id) == ("Budget-Tour", "/budget", "budget")
    assert service.link_for(None, "en") is None
    assert service.link_for("page.gone", "en") is None
    assert service.link_for("page.admin", "en") is None
    assert service.link_for("page.admin", "en", frozenset({"manager"})) is None
    assert service.link_for("page.admin", "en", frozenset({"admin"})) is not None


async def test_the_wire_answers_with_the_apps_models() -> None:
    answer = AssistantAnswer(text="See Spending.", topic_id="report.spending", model="m")
    store = InMemoryAssistantStore(int_ids=True)
    service = AssistantService(store, store, ScriptedAssistant(script=[answer]), corpus(), now=lambda: NOW)
    result = await service.ask(ADA, question="spending", locale="en")
    response = service.ask_out(result, "en")
    assert response.thread.id == 1 and response.question.id == 2 and response.answer.id == 3
    assert response.question.link is None and not response.question.used_data
    assert response.answer.link is not None and response.answer.link.route == "/reports/spending"
    detail = service.detail_out(result.thread, await service.messages(result.thread), "en")
    assert detail.id == 1 and [m.role for m in detail.messages] == ["USER", "ASSISTANT"]
    assert detail.model_dump(mode="json")["created_at"] == "2026-12-02T15:30:00Z"
    failed = MemoryMessage(
        id=4,
        thread_id=1,
        user_id=1,
        role="assistant",
        body="x",
        created_at=NOW,
        tool_calls=({"name": "spend", "ok": False}, {"ok": True}),
    )
    out = service.message_out(failed, "en")
    assert (out.role, out.used_data, out.tools_used) == ("ASSISTANT", False, [])


async def test_the_links_are_the_apps_own_class() -> None:
    """0.35, ``wire.link``: keksdose's link carries its own description into the document, so
    the service builds that class — a message model naming it would refuse the kit's."""

    class KeksdoseLink(AssistantLink):
        """Where an answer points."""

    class KeksdoseMessage(AssistantMessageOut):
        link: KeksdoseLink | None = None

    answer = AssistantAnswer(text="See Spending.", topic_id="report.spending", model="m")
    store = InMemoryAssistantStore()
    wire = AssistantWire(link=KeksdoseLink, message=KeksdoseMessage)
    service = AssistantService(store, store, ScriptedAssistant(script=[answer]), corpus(), wire=wire, now=lambda: NOW)
    assert isinstance(service.link_for("report.spending", "en"), KeksdoseLink)
    result = await service.ask(ADA, question="spending", locale="en")
    out = service.message_out(result.answer, "en")
    assert isinstance(out, KeksdoseMessage) and isinstance(out.link, KeksdoseLink)


async def test_uuid_ids_are_the_default() -> None:
    service, _, _ = make()
    result = await service.ask(ADA, question="hi", locale="en")
    assert isinstance(service.thread_out(result.thread).id, UUID)


# --- the handoff and the retention ------------------------------------------------------------


def _row(role: str, body: str) -> MemoryMessage:
    return MemoryMessage(id=uuid4(), thread_id=1, user_id=1, role=role, body=body, created_at=NOW)


def test_the_transcript_keeps_the_tail_that_fits() -> None:
    rows = [_row("USER", "Where is 2fa?"), _row("ASSISTANT", " Under Security. ")]
    assert transcript_for(rows, you="You", assistant="Assistant", elided="[…]", budget=200) == (
        "You: Where is 2fa?\n\nAssistant: Under Security."
    )
    long = [_row("USER", f"q{i}") for i in range(12)]
    text = transcript_for(long, you="You", assistant="A", elided="[earlier turns left out]", budget=1000)
    assert text.startswith("[earlier turns left out]\nYou: q2") and text.endswith("You: q11")
    assert (
        transcript_for(rows, you="You", assistant="Assistant", elided="[…]", budget=30)
        == "[…]\nAssistant: Under Security."
    )
    assert transcript_for(rows, you="You", assistant="Assistant", elided="[…]", budget=5) == "[…]"


async def test_idle_conversations_expire() -> None:
    service, store, _ = make()
    old = await service.ask(ADA, question="old", locale="en")
    old.thread.last_message_at = NOW - timedelta(days=91)  # type: ignore[misc]
    kept = await service.ask(ADA, question="new", locale="en")
    assert await delete_expired_conversations(store, keep=timedelta(days=90), now=NOW) == 1
    assert list(store.threads_by_id) == [kept.thread.id]


def test_the_refusals_carry_their_code_status_and_limit() -> None:
    quota = AssistantError("assistant_quota", limit=40)
    assert (str(quota), quota.status_code, quota.code, quota.extra) == (
        "Daily limit of 40 questions reached",
        429,
        "assistant_quota",
        {"limit": 40},
    )
    disabled = AssistantError("assistant_disabled")
    assert (str(disabled), disabled.status_code, disabled.extra) == ("The help assistant is not available", 404, {})
    assert AssistantError("assistant_demo_refused").status_code == 403
    assert AssistantError("assistant_empty_question").status_code == 400
    assert str(AssistantError("assistant_not_found")) == "Conversation not found"
