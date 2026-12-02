"""The ports the assistant service runs on: the app's conversations and its usage ledger.

Each app implements them over its own tables, on the request's session, and **flushes, never
commits**. The rows are the app's ORM objects; the kit reads the attributes below.

* The conversations — keksdose's ``assistant_threads``/``assistant_messages`` (UUID ids,
  user-scoped RLS), kastlan's (int ids, its ``company_id`` from the store's own context). A
  thread has no status and no unread count: nobody is on the other end. Its messages go with
  it (CASCADE), and the person who wrote them may delete it.
* The usage ledger — keksdose's ``assistant_usage`` (audit 2026-10-30 F-18): one entry per
  answered question with its model and tokens, and NOTHING that points at a conversation, so
  deleting one gives back neither the day's questions nor the operator's spend. Every daily
  ceiling counts it. kastlan counted its stored questions instead: a store may answer
  ``questions_since`` from its messages, at the cost of that hole.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

__all__ = [
    "ROLE_ASSISTANT",
    "ROLE_USER",
    "AssistantLedger",
    "AssistantMessageRecord",
    "AssistantStore",
    "AssistantThreadRecord",
    "ExpiringAssistantStore",
    "NewMessage",
    "ThreadId",
    "UsageEntry",
]

#: A conversation's id: keksdose's UUID, kastlan's integer.
type ThreadId = UUID | int

#: Who spoke (keksdose's stored values). The service reads a row's role case-insensitively,
#: so kastlan's lowercase rows read the same.
ROLE_USER = "USER"
ROLE_ASSISTANT = "ASSISTANT"


class AssistantThreadRecord(Protocol):
    """One conversation, titled from its first question."""

    @property
    def id(self) -> Any: ...
    @property
    def user_id(self) -> int: ...
    @property
    def subject(self) -> str: ...
    @property
    def created_at(self) -> datetime: ...
    @property
    def last_message_at(self) -> datetime: ...


class AssistantMessageRecord(Protocol):
    """One turn: a question, or the answer to one."""

    @property
    def id(self) -> Any: ...
    @property
    def role(self) -> str: ...
    @property
    def body(self) -> str: ...
    @property
    def created_at(self) -> datetime: ...
    #: The corpus topic an answer pointed at — an id, never a URL, so a link cannot outlive
    #: its screen.
    @property
    def topic_id(self) -> str | None: ...
    @property
    def data_question(self) -> bool: ...
    @property
    def answered(self) -> bool: ...
    #: What was run to answer it (``ToolOutcome.as_log`` rows), ``None`` for nothing.
    @property
    def tool_calls(self) -> Sequence[Mapping[str, Any]] | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class NewMessage:
    """A message to store. ``tool_calls`` is ``None`` (SQL NULL) when nothing ran — "answered
    from the help" and "ran a report that came back empty" are different turns."""

    role: str
    body: str
    topic_id: str | None = None
    data_question: bool = False
    answered: bool = True
    tool_calls: tuple[Mapping[str, Any], ...] | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageEntry:
    """One answered question's cost — a day, a model, two counts — and nothing it said.
    ``user_id`` is blanked (SET NULL), never deleted, when the account goes."""

    user_id: int
    created_at: datetime
    #: The model the tokens are PRICED at (a fallback's: the port's model, which the failed
    #: rounds ran on); ``None`` when none was named.
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    #: The turn ran at least one data tool: the data ceiling counts exactly these.
    ran_tools: bool


class AssistantStore[ThreadT: AssistantThreadRecord, MessageT: AssistantMessageRecord](Protocol):
    """One account's conversations. Flushes, never commits."""

    async def threads(self, user_id: int, *, limit: int) -> Sequence[ThreadT]:
        """The account's conversations, the latest ``last_message_at`` first, at most ``limit``."""

    async def thread(self, thread_id: ThreadId) -> ThreadT | None:
        """The conversation, or ``None``; the service checks it is the caller's."""

    async def messages(self, thread: ThreadT) -> Sequence[MessageT]:
        """Its messages, oldest first (``created_at``, then ``id``)."""

    async def recent(self, thread: ThreadT, *, limit: int) -> Sequence[MessageT]:
        """Its last ``limit`` messages, oldest first."""

    async def open_thread(self, user_id: int, *, subject: str, at: datetime) -> ThreadT:
        """A new conversation with ``created_at`` and ``last_message_at`` at ``at``."""

    async def add_message(self, thread: ThreadT, message: NewMessage, *, user_id: int, at: datetime) -> MessageT:
        """Store ``message`` at ``at`` and move the thread's ``last_message_at`` to it."""

    async def delete_thread(self, thread: ThreadT) -> None:
        """Delete the conversation and its messages; the ledger keeps its entries."""


class ExpiringAssistantStore(Protocol):
    """kastlan's retention: conversations idle past a cutoff go, in every tenant (run with
    the app's bypassing session, daily)."""

    async def delete_threads_idle_since(self, cutoff: datetime) -> int:
        """Delete every conversation whose ``last_message_at`` is before ``cutoff``; how many."""


class AssistantLedger(Protocol):
    """The usage ledger: append-only, global (per account, not per tenant)."""

    async def record(self, entry: UsageEntry) -> None:
        """Append one entry; flush, never commit."""

    async def questions_since(self, user_id: int, since: datetime) -> int:
        """The account's entries since ``since``."""

    async def data_questions_since(self, user_id: int, since: datetime) -> int:
        """The account's entries with ``ran_tools`` since ``since``."""

    async def demo_questions_since(self, since: datetime) -> int:
        """Every demo account's entries since ``since``: the whole anonymous population's."""
