"""Fakes of the assistant's ports and model, for the kit's and the apps' tests.

No FastAPI, no database, no model: :class:`InMemoryAssistantStore` keeps the conversations
and the usage ledger in lists (both ports, so one object serves the service twice), and
:class:`ScriptedAssistant` answers from a queue — an :class:`AssistantAnswer` to give, or an
exception to raise — and records every question it was asked, so a test sees what reached the
model (the history, the toolkit) without a key.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from eifi1_server_kit.assistant.model import AssistantAnswer, Turn
from eifi1_server_kit.assistant.ports import NewMessage, ThreadId, UsageEntry
from eifi1_server_kit.assistant.tools import NO_TOOLS, Toolkit

__all__ = ["AskedModel", "InMemoryAssistantStore", "MemoryMessage", "MemoryThread", "ScriptedAssistant"]


@dataclass(slots=True, kw_only=True)
class MemoryThread:
    id: ThreadId
    user_id: int
    subject: str
    created_at: datetime
    last_message_at: datetime


@dataclass(slots=True, kw_only=True)
class MemoryMessage:
    id: ThreadId
    thread_id: ThreadId
    user_id: int
    role: str
    body: str
    created_at: datetime
    topic_id: str | None = None
    data_question: bool = False
    answered: bool = True
    tool_calls: tuple[Mapping[str, Any], ...] | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class InMemoryAssistantStore:
    """The conversations and the ledger in memory. ``int_ids=True`` numbers them as kastlan
    does; UUIDs otherwise (keksdose). ``demo_users`` are the accounts the demo count reads.
    ``entries`` is the ledger. Nothing to commit."""

    def __init__(self, *, int_ids: bool = False, demo_users: Iterable[int] = ()) -> None:
        self.threads_by_id: dict[ThreadId, MemoryThread] = {}
        self.messages_by_thread: dict[ThreadId, list[MemoryMessage]] = {}
        self.entries: list[UsageEntry] = []
        self.demo_users: set[int] = set(demo_users)
        self._int_ids = int_ids
        self._next = 0

    def _id(self) -> ThreadId:
        self._next += 1
        return self._next if self._int_ids else uuid4()

    # -- AssistantStore ------------------------------------------------------------------------

    async def threads(self, user_id: int, *, limit: int) -> Sequence[MemoryThread]:
        mine = [t for t in self.threads_by_id.values() if t.user_id == user_id]
        return sorted(mine, key=lambda t: t.last_message_at, reverse=True)[:limit]

    async def thread(self, thread_id: ThreadId) -> MemoryThread | None:
        return self.threads_by_id.get(thread_id)

    async def messages(self, thread: MemoryThread) -> Sequence[MemoryMessage]:
        return list(self.messages_by_thread.get(thread.id, []))

    async def recent(self, thread: MemoryThread, *, limit: int) -> Sequence[MemoryMessage]:
        return list(self.messages_by_thread.get(thread.id, []))[-limit:]

    async def open_thread(self, user_id: int, *, subject: str, at: datetime) -> MemoryThread:
        thread = MemoryThread(id=self._id(), user_id=user_id, subject=subject, created_at=at, last_message_at=at)
        self.threads_by_id[thread.id] = thread
        self.messages_by_thread[thread.id] = []
        return thread

    async def add_message(
        self, thread: MemoryThread, message: NewMessage, *, user_id: int, at: datetime
    ) -> MemoryMessage:
        row = MemoryMessage(
            id=self._id(),
            thread_id=thread.id,
            user_id=user_id,
            role=message.role,
            body=message.body,
            created_at=at,
            topic_id=message.topic_id,
            data_question=message.data_question,
            answered=message.answered,
            tool_calls=message.tool_calls,
            model=message.model,
            input_tokens=message.input_tokens,
            output_tokens=message.output_tokens,
        )
        self.messages_by_thread.setdefault(thread.id, []).append(row)
        thread.last_message_at = at
        return row

    async def delete_thread(self, thread: MemoryThread) -> None:
        self.threads_by_id.pop(thread.id, None)
        self.messages_by_thread.pop(thread.id, None)

    async def delete_threads_idle_since(self, cutoff: datetime) -> int:
        idle = [t for t in self.threads_by_id.values() if t.last_message_at < cutoff]
        for thread in idle:
            await self.delete_thread(thread)
        return len(idle)

    # -- AssistantLedger -----------------------------------------------------------------------

    async def record(self, entry: UsageEntry) -> None:
        self.entries.append(entry)

    async def questions_since(self, user_id: int, since: datetime) -> int:
        return sum(1 for e in self.entries if e.user_id == user_id and e.created_at >= since)

    async def data_questions_since(self, user_id: int, since: datetime) -> int:
        return sum(1 for e in self.entries if e.user_id == user_id and e.ran_tools and e.created_at >= since)

    async def demo_questions_since(self, since: datetime) -> int:
        return sum(1 for e in self.entries if e.user_id in self.demo_users and e.created_at >= since)


@dataclass(frozen=True, slots=True)
class AskedModel:
    """One call :class:`ScriptedAssistant` received."""

    question: str
    history: tuple[Turn, ...]
    locale: str
    toolkit: Toolkit[Any]


@dataclass(slots=True)
class ScriptedAssistant:
    """A model port that answers from ``script`` in order — each an answer to give or an
    exception to raise; ``default`` once the script runs out. ``calls`` holds what it was asked."""

    script: list[AssistantAnswer | BaseException] = field(default_factory=list)
    default: AssistantAnswer = field(default_factory=lambda: AssistantAnswer(text="An answer.", model="scripted"))
    model_name: str = "scripted"
    generative: bool = True
    calls: list[AskedModel] = field(default_factory=list)

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[Turn],
        locale: str,
        toolkit: Toolkit[Any] = NO_TOOLS,
    ) -> AssistantAnswer:
        self.calls.append(AskedModel(question, tuple(history), locale, toolkit))
        step = self.script.pop(0) if self.script else self.default
        if isinstance(step, BaseException):
            raise step
        return step
