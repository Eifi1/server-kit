"""The help assistant's turn: the gates, the conversation, the model, the stored answer.

keksdose ``domain/services/assistant_service.py`` (live #208, #304, audit F-18) and kastlan's
port ``AssistantService``, as one service over the ports of
:mod:`eifi1_server_kit.assistant.ports` and the model port. Layer 2: no FastAPI, no database;
the kit never commits::

    service = AssistantService(store, ledger, model, CORPUS, enabled=settings.assistant_enabled,
                               limits=AssistantLimits(daily=settings.assistant_daily_limit, …))
    result = await service.ask(user, question=payload.question, locale=payload.locale,
                               thread_id=thread_id, toolkit=toolkit)

**It cannot be switched on by accident**: ``enabled`` is the operator's install switch, and
every read but :meth:`AssistantService.status` refuses while it is off (404). **It cannot be
run in a loop**: a per-user ceiling a UTC day, a demo session's own lower one, and the whole
demo population's total — the half a script asking for fresh demo sessions cannot walk
around — all counted over the usage ledger, which a deleted conversation does not take along.
0 is "no ceiling". UTC because the ceiling is about cost: a midnight the client could move
would be a ceiling the client could reset.

**The question is stored before the model is asked**, so a model that times out leaves what
somebody typed in the thread. **A failing model costs nobody their answer**: whatever it
raises, the corpus search's best topic answers instead (``answered=False``), carrying the
tokens the failed call was billed and — when tools had already run — what they found. The
ledger entry is written either way: the ceiling counts an expensive failure too.

**What keksdose's users see stays theirs** (0.35): an empty answer is stored as
``texts.no_match`` and not answered, a refusal carries its code on the answer, and a failing
model is logged — each the kit's default, and each an option an app that never did it turns off
(``fill_empty_answers=False``, ``coded_refusals=False``, ``log_model_failures=False``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from eifi1_server_kit.assistant.corpus import HelpCorpus
from eifi1_server_kit.assistant.errors import (
    ASSISTANT_DEMO_REFUSED,
    ASSISTANT_DISABLED,
    ASSISTANT_EMPTY_QUESTION,
    ASSISTANT_NOT_FOUND,
    ASSISTANT_QUOTA,
    AssistantError,
    AssistantErrorCode,
)
from eifi1_server_kit.assistant.model import (
    UNAVAILABLE_MODEL,
    AssistantAnswer,
    AssistantModel,
    AssistantModelError,
    ToolsRanError,
    Turn,
)
from eifi1_server_kit.assistant.ports import (
    ROLE_ASSISTANT,
    ROLE_USER,
    AssistantLedger,
    AssistantMessageRecord,
    AssistantStore,
    AssistantThreadRecord,
    ExpiringAssistantStore,
    NewMessage,
    ThreadId,
    UsageEntry,
)
from eifi1_server_kit.assistant.schemas import (
    MAX_QUESTION,
    AssistantAskResponse,
    AssistantLink,
    AssistantMessageOut,
    AssistantStatus,
    AssistantStatusBase,
    AssistantThreadDetail,
    AssistantThreadRow,
    AssistantWire,
)
from eifi1_server_kit.assistant.texts import DEFAULT_TEXTS, AssistantTexts
from eifi1_server_kit.assistant.tools import NO_TOOLS, Toolkit
from eifi1_server_kit.clock import Clock, utc_now

__all__ = [
    "HANDOFF_TURNS",
    "AskResult",
    "AssistantLimits",
    "AssistantService",
    "AssistantUser",
    "delete_expired_conversations",
    "transcript_for",
]

logger = logging.getLogger("eifi1_server_kit.assistant")

#: How much of a conversation goes to a person (keksdose dev#560): five exchanges.
HANDOFF_TURNS = 10


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantUser:
    """The signed-in account, as the service needs it."""

    id: int
    is_demo: bool = False
    #: The reader's roles: a link to a topic with roles is offered only to a holder of one.
    roles: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantLimits:
    """The ceilings and sizes — both apps' values the defaults. A ceiling of 0 is none."""

    #: Questions per account a UTC day.
    daily: int = 40
    #: …for a demo session, which is a fresh account per visit.
    demo_daily: int = 5
    #: …for every demo session together: what the anonymous population may spend a day.
    demo_total: int = 200
    #: The operator's off switch for demo sessions, without a deploy (keksdose).
    allow_demo: bool = True
    #: Earlier messages sent with a question: bounded, or a long conversation's every
    #: question would cost more than the last.
    history_turns: int = 6
    #: Conversations a list shows.
    threads_listed: int = 50
    #: A new conversation's subject: its first question, cut to this.
    subject_chars: int = 120


@dataclass(frozen=True, slots=True)
class AskResult:
    """One turn's rows: the conversation, the question and the answer."""

    thread: AssistantThreadRecord
    question: AssistantMessageRecord
    answer: AssistantMessageRecord


def _is_user(row: AssistantMessageRecord) -> bool:
    return row.role.upper() == ROLE_USER


class AssistantService:
    """The assistant over the app's ports and model.

    ``fill_empty_answers`` (0.35; on by default): an answer with no text is stored as
    ``texts.no_match`` (the app's sentence) and not answered, so the client offers a person; off
    (keksdose), it is stored as the model gave it. ``coded_refusals`` (0.35; on by default): a
    refusal answers ``{"detail", "code"}`` (and the quota's ``limit``); off (keksdose), the same
    status and sentence as ``{"detail"}`` alone — :class:`AssistantError` keeps the code either
    way, for the app's own code. ``log_model_failures`` (0.35; on by default): a model that
    fails is a WARNING naming its exception's class; off (keksdose, which records its metric
    and nothing else), the turn answers from the corpus without a line."""

    def __init__(
        self,
        store: AssistantStore[Any, Any],
        ledger: AssistantLedger,
        model: AssistantModel,
        corpus: HelpCorpus,
        *,
        enabled: bool = True,
        limits: AssistantLimits | None = None,
        texts: AssistantTexts = DEFAULT_TEXTS,
        wire: AssistantWire | None = None,
        now: Clock = utc_now,
        fill_empty_answers: bool = True,
        coded_refusals: bool = True,
        log_model_failures: bool = True,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.model = model
        self.corpus = corpus
        self.enabled = enabled
        self.limits = limits or AssistantLimits()
        self.texts = texts
        self.wire = wire or AssistantWire()
        self.now = now
        self.fill_empty_answers = fill_empty_answers
        self.coded_refusals = coded_refusals
        self.log_model_failures = log_model_failures

    # -- the gates ---------------------------------------------------------------------------

    def _refusal(self, code: AssistantErrorCode, *, limit: int | None = None) -> AssistantError:
        return AssistantError(code, limit=limit, coded=self.coded_refusals)

    def require_enabled(self) -> None:
        """404 ``assistant_disabled`` while the install switch is off."""
        if not self.enabled:
            raise self._refusal(ASSISTANT_DISABLED)

    def offered(self, user: AssistantUser) -> bool:
        """Whether ``user`` is offered the assistant (0.35): the switch is on, and a demo session
        is allowed. What :meth:`status` answers as ``enabled`` — an app's ``status_extra`` asks
        this rather than repeating the rule (keksdose's data counter answers only then)."""
        return self.enabled and not (user.is_demo and not self.limits.allow_demo)

    def limit_for(self, user: AssistantUser) -> int:
        """The per-day ceiling that applies to ``user``: a demo session's own, or the account's."""
        return self.limits.demo_daily if user.is_demo else self.limits.daily

    def _midnight(self) -> datetime:
        return self.now().replace(hour=0, minute=0, second=0, microsecond=0)

    async def used_today(self, user_id: int) -> int:
        """The account's questions since midnight UTC."""
        return await self.ledger.questions_since(user_id, self._midnight())

    async def demo_used_today(self) -> int:
        """Every demo session's questions since midnight UTC."""
        return await self.ledger.demo_questions_since(self._midnight())

    async def data_used_today(self, user_id: int) -> int:
        """The account's questions that ran a data tool since midnight UTC — the app's data
        ceiling counts these (a refused data question ran nothing and costs nothing extra)."""
        return await self.ledger.data_questions_since(user_id, self._midnight())

    async def remaining(self, user: AssistantUser) -> int:
        """Questions ``user`` may still ask today under EVERY ceiling :meth:`ask` enforces;
        -1 is unbounded. The demo population's count is read only when it can bind."""
        limit = self.limit_for(user)
        per_user = -1 if limit <= 0 else max(0, limit - await self.used_today(user.id))
        total = self.limits.demo_total
        if not user.is_demo or total <= 0:
            return per_user
        population = max(0, total - await self.demo_used_today())
        return population if per_user < 0 else min(per_user, population)

    async def status(self, user: AssistantUser, **extra: Any) -> AssistantStatusBase:
        """``GET /assistant/status``: off (``enabled: false``, 0 left) unless :meth:`offered` —
        the entry point hides rather than offering a door that 404s or 403s. ``extra`` are the
        app's own fields (keksdose's ``data_*``); ``ai`` is filled when ``wire.status`` is an
        :class:`AssistantStatus`, and left out of an :class:`AssistantStatusBase` that is not."""
        limit = self.limit_for(user)
        ai = {"ai": self.model.generative} if issubclass(self.wire.status, AssistantStatus) else {}
        if not self.offered(user):
            return self.wire.status(enabled=False, remaining=0, limit=limit, **ai, **extra)
        return self.wire.status(enabled=True, remaining=await self.remaining(user), limit=limit, **ai, **extra)

    # -- the conversations -------------------------------------------------------------------

    async def threads(self, user: AssistantUser) -> list[AssistantThreadRecord]:
        self.require_enabled()
        return list(await self.store.threads(user.id, limit=self.limits.threads_listed))

    async def thread(self, user: AssistantUser, thread_id: ThreadId) -> AssistantThreadRecord:
        """The caller's conversation; somebody else's and a made-up id are both 404."""
        self.require_enabled()
        thread: AssistantThreadRecord | None = await self.store.thread(thread_id)
        if thread is None or thread.user_id != user.id:
            raise self._refusal(ASSISTANT_NOT_FOUND)
        return thread

    async def messages(self, thread: AssistantThreadRecord) -> list[AssistantMessageRecord]:
        return list(await self.store.messages(thread))

    async def delete_thread(self, user: AssistantUser, thread_id: ThreadId) -> None:
        """Every word of it goes; what it cost stays in the ledger."""
        await self.store.delete_thread(await self.thread(user, thread_id))

    # -- the turn ----------------------------------------------------------------------------

    async def ask(
        self,
        user: AssistantUser,
        *,
        question: str,
        locale: str,
        thread_id: ThreadId | None = None,
        toolkit: Toolkit[Any] = NO_TOOLS,
    ) -> AskResult:
        """One turn, in a new conversation or continuing ``thread_id``.

        ``toolkit`` is what the app's gate granted this request (keksdose: its report tools on
        the request's session and budget), or none with the reason — resolved by the app,
        because a service that could build its own tool context could build one for a tenant
        the request never established access to. Refusals, in order: off (404), not the
        caller's conversation (404), an empty question (400), a refused demo (403), the day's
        ceiling (429), the demo population's (429)."""
        self.require_enabled()
        thread = await self.thread(user, thread_id) if thread_id is not None else None
        text = question.strip()[:MAX_QUESTION]
        if not text:
            raise self._refusal(ASSISTANT_EMPTY_QUESTION)
        if user.is_demo and not self.limits.allow_demo:
            raise self._refusal(ASSISTANT_DEMO_REFUSED)
        limit = self.limit_for(user)
        if limit > 0 and await self.used_today(user.id) >= limit:
            raise self._refusal(ASSISTANT_QUOTA, limit=limit)
        total = self.limits.demo_total
        if user.is_demo and total > 0 and await self.demo_used_today() >= total:
            raise self._refusal(ASSISTANT_QUOTA, limit=total)

        now = self.now()
        history: list[Turn] = []
        if thread is None:
            thread = await self.store.open_thread(user.id, subject=text[: self.limits.subject_chars], at=now)
        elif self.limits.history_turns > 0:
            history = [
                Turn("user" if _is_user(row) else "assistant", row.body)
                for row in await self.store.recent(thread, limit=self.limits.history_turns)
            ]
        asked = await self.store.add_message(thread, NewMessage(role=ROLE_USER, body=text), user_id=user.id, at=now)
        answer = await self._answer(text, history, locale, toolkit)
        if self.fill_empty_answers and not answer.text.strip():
            # An empty bubble is never an answer (kastlan's NO_ANSWER).
            answer = replace(answer, text=self.texts.say(self.texts.no_match, locale), answered=False)
        replied = await self.store.add_message(
            thread,
            NewMessage(
                role=ROLE_ASSISTANT,
                body=answer.text,
                topic_id=answer.topic_id,
                data_question=answer.data_question,
                answered=answer.answered,
                tool_calls=tuple(answer.tool_calls) or None,
                model=answer.model or None,
                input_tokens=answer.input_tokens,
                output_tokens=answer.output_tokens,
            ),
            user_id=user.id,
            at=(answered_at := self.now()),
        )
        await self.ledger.record(
            UsageEntry(
                user_id=user.id,
                created_at=answered_at,
                model=self._billed_model(answer),
                input_tokens=answer.input_tokens,
                output_tokens=answer.output_tokens,
                ran_tools=bool(answer.tool_calls),
            )
        )
        return AskResult(thread, asked, replied)

    def _billed_model(self, answer: AssistantAnswer) -> str | None:
        """A fallback names no model that wrote it, but its tokens were spent on the port's."""
        if answer.model == UNAVAILABLE_MODEL:
            return self.model.model_name
        return answer.model or None

    async def _answer(self, question: str, history: list[Turn], locale: str, toolkit: Toolkit[Any]) -> AssistantAnswer:
        try:
            return await self.model.answer(question=question, history=history, locale=locale, toolkit=toolkit)
        except ToolsRanError as ran:
            self._log(ran)
            if not ran.headlines:
                answer = self._unreachable(question, locale)
                return replace(
                    answer,
                    data_question=True,
                    tool_calls=ran.tool_calls,
                    input_tokens=ran.tokens[0],
                    output_tokens=ran.tokens[1],
                )
            return AssistantAnswer(
                text=self.texts.say(self.texts.unreachable_found, locale, found=" ".join(ran.headlines)),
                topic_id=ran.topic_id,
                data_question=True,
                model=UNAVAILABLE_MODEL,
                tool_calls=ran.tool_calls,
                input_tokens=ran.tokens[0],
                output_tokens=ran.tokens[1],
            )
        except AssistantModelError as failed:
            self._log(failed)
            return replace(
                self._unreachable(question, locale), input_tokens=failed.tokens[0], output_tokens=failed.tokens[1]
            )
        except Exception as exc:  # any provider failure degrades to the search
            self._log(exc)
            return self._unreachable(question, locale)

    def _log(self, exc: Exception) -> None:
        # The class only: a provider's message can quote the request, i.e. the question.
        if self.log_model_failures:
            logger.warning("the assistant's model failed (%s); answered from the corpus", type(exc).__name__)

    def _unreachable(self, question: str, locale: str) -> AssistantAnswer:
        """The search's best topic, offered as the closest match, or an apology."""
        hits = self.corpus.search(question, locale, limit=1)
        if not hits:
            return AssistantAnswer(
                text=self.texts.say(self.texts.unreachable, locale), answered=False, model=UNAVAILABLE_MODEL
            )
        return AssistantAnswer(
            text=self.texts.say(self.texts.unreachable_closest, locale, title=hits[0].title),
            topic_id=hits[0].id,
            answered=False,
            model=UNAVAILABLE_MODEL,
        )

    # -- the wire ----------------------------------------------------------------------------

    def link_for(self, topic_id: str | None, locale: str, roles: frozenset[str] = frozenset()) -> AssistantLink | None:
        """A stored topic id as a link (``wire.link``), or ``None``: for an id the corpus no longer
        has (the button simply stops showing) and for a topic whose roles the reader holds none of."""
        topic = self.corpus.topic(topic_id, locale) if topic_id else None
        if topic is None or (topic.roles and not set(topic.roles) & roles):
            return None
        return self.wire.link(topic_id=topic.id, title=topic.title, route=topic.link, tour_id=topic.tour_id)

    def message_out(
        self, row: AssistantMessageRecord, locale: str, roles: frozenset[str] = frozenset()
    ) -> AssistantMessageOut:
        """A message on the wire; ``used_data`` and ``tools_used`` from the calls that
        SUCCEEDED — a turn whose every tool failed answered from nothing."""
        ran = [str(call["name"]) for call in (row.tool_calls or ()) if call.get("ok") and call.get("name")]
        return self.wire.message(
            id=row.id,
            role=ROLE_USER if _is_user(row) else ROLE_ASSISTANT,
            body=row.body,
            created_at=row.created_at,
            link=self.link_for(row.topic_id, locale, roles),
            data_question=row.data_question,
            used_data=bool(ran),
            tools_used=ran,
            answered=row.answered,
        )

    def thread_out(self, thread: AssistantThreadRecord) -> AssistantThreadRow:
        return self.wire.thread(
            id=thread.id,
            subject=thread.subject,
            last_message_at=thread.last_message_at,
            created_at=thread.created_at,
        )

    def detail_out(
        self,
        thread: AssistantThreadRecord,
        messages: Sequence[AssistantMessageRecord],
        locale: str,
        roles: frozenset[str] = frozenset(),
    ) -> AssistantThreadDetail:
        return self.wire.detail(
            **self.thread_out(thread).model_dump(),
            messages=[self.message_out(row, locale, roles) for row in messages],
        )

    def ask_out(self, result: AskResult, locale: str, roles: frozenset[str] = frozenset()) -> AssistantAskResponse:
        return self.wire.ask(
            thread=self.thread_out(result.thread),
            question=self.message_out(result.question, locale, roles),
            answer=self.message_out(result.answer, locale, roles),
        )


def transcript_for(
    messages: Sequence[AssistantMessageRecord],
    *,
    you: str,
    assistant: str,
    elided: str,
    budget: int,
    turns: int = HANDOFF_TURNS,
) -> str:
    """The tail of a conversation as plain text for a person (keksdose dev#560, the support
    chat's "ask a person"): the last ``turns`` messages, ``"{you}: …"`` and
    ``"{assistant}: …"``, trimmed from the FRONT until it fits ``budget`` characters — the
    last thing said is what somebody is stuck on — with ``elided`` on top when anything was
    cut. The labels are the caller's, in the conversation's language."""
    lines = [f"{you if _is_user(row) else assistant}: {row.body.strip()}" for row in messages[-turns:]]
    while lines:
        marker = f"{elided}\n" if len(lines) < len(messages) else ""
        body = marker + "\n\n".join(lines)
        if len(body) <= budget:
            return body
        lines.pop(0)
    return elided


async def delete_expired_conversations(store: ExpiringAssistantStore, *, keep: timedelta, now: datetime) -> int:
    """Delete the conversations idle for longer than ``keep`` (kastlan: 90 days, daily); how many."""
    return await store.delete_threads_idle_since(now - keep)
