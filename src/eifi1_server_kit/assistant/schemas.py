"""The assistant's wire shapes (``/assistant``), keksdose's — names and fields.

kastlan's differ in four places, all moved to keksdose's here: a link's ``route`` and
``tour_id`` (kastlan ``href`` and ``tour: bool``), a role ``USER``/``ASSISTANT`` (kastlan
lowercase), the thread list ``{threads: [...]}`` (kastlan a bare list) and the thread
detail flat (kastlan ``{thread, messages}``). Ids are ``UUID | int``: keksdose's UUIDs,
kastlan's integers. An app whose generated client wants ONE id type subclasses the models
that carry one, narrowing ``id`` (and the fields holding them), and hands the subclasses to
the service and the router as an :class:`AssistantWire`; keksdose adds its ``data_*`` fields
to the status the same way — to :class:`AssistantStatusBase`, whose document has no ``ai``
(0.35) — and words its link's description in its own :class:`AssistantLink` subclass.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field

from eifi1_server_kit.auth.schemas import UtcDateTime

__all__ = [
    "MAX_QUESTION",
    "AssistantAsk",
    "AssistantAskResponse",
    "AssistantLink",
    "AssistantMessageOut",
    "AssistantStatus",
    "AssistantStatusBase",
    "AssistantThreadDetail",
    "AssistantThreadRow",
    "AssistantThreadsResponse",
    "AssistantWire",
]

#: The longest question: a help question, not a document (both apps).
MAX_QUESTION = 500


class AssistantAsk(BaseModel):
    """``POST /assistant/ask``'s body."""

    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    #: The answer's language — the UI's, passed rather than sniffed from Accept-Language,
    #: which is the browser's opinion rather than the user's setting.
    locale: str = Field(default="en", max_length=10)


class AssistantLink(BaseModel):
    """Where an answer points, resolved from the stored topic id when it is read: a screen
    renamed since simply stops offering a button."""

    topic_id: str
    title: str
    #: The path, with ``?focus=`` for a card (and ``?tour=`` for a tour, where the corpus says so).
    route: str
    #: Set when the topic IS a guided tour: the client offers "take the tour".
    tour_id: str | None = None


class AssistantMessageOut(BaseModel):
    id: UUID | int
    #: ``USER`` or ``ASSISTANT``.
    role: str
    body: str
    created_at: UtcDateTime
    link: AssistantLink | None = None
    #: The question was about the user's own figures. With ``used_data`` false the client
    #: says, in its own words, that the assistant cannot see them.
    data_question: bool = False
    #: The answer was computed FROM those figures: a tool ran and succeeded. Derived from what
    #: ran rather than stored, so the two cannot disagree.
    used_data: bool = False
    #: The tools that produced it, in call order: an answer whose provenance is only in its
    #: prose is not checkable.
    tools_used: Sequence[str] = Field(default_factory=list)
    #: False: "I don't know this one" — the client offers a person.
    answered: bool = True


class AssistantThreadRow(BaseModel):
    id: UUID | int
    #: The first question, trimmed: nobody titles a chat with a machine.
    subject: str
    last_message_at: UtcDateTime
    created_at: UtcDateTime


class AssistantThreadDetail(AssistantThreadRow):
    #: A sequence, so an app's subclass narrows it to its own message model.
    messages: Sequence[AssistantMessageOut]


class AssistantThreadsResponse(BaseModel):
    threads: Sequence[AssistantThreadRow]


class AssistantAskResponse(BaseModel):
    thread: AssistantThreadRow
    question: AssistantMessageOut
    answer: AssistantMessageOut


class AssistantStatusBase(BaseModel):
    """The status without ``ai`` (0.35): an app whose client never had it (keksdose) subclasses
    this one for its own fields and hands it over as ``AssistantWire.status``; the service fills
    ``ai`` only into an :class:`AssistantStatus`."""

    enabled: bool
    #: Questions left today under every ceiling; -1 when there is none.
    remaining: int
    limit: int


class AssistantStatus(AssistantStatusBase):
    """What the client needs before it offers the feature at all — the one route that
    answers while the assistant is off, ``enabled: false``, so the entry point hides."""

    #: A generative model writes the answers (kastlan's ``ai``): the client says where a
    #: question goes. False: the help texts alone.
    ai: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantWire:
    """The models the service answers with and the router declares: the kit's, or an app's
    subclasses of them (narrowed ids, its own status fields; ``ask_body``, 0.35, the body
    ``POST /ask`` reads — keksdose's holds ``locale`` to 8 characters).

    0.35: ``link`` is the class :meth:`AssistantService.link_for` builds — an app's subclass,
    which its ``message`` model names as its ``link``, carries the app's own description into
    the document — and ``status`` may be an :class:`AssistantStatusBase`, which answers without
    ``ai`` (the kit's :class:`AssistantStatus` with it stays the default)."""

    ask_body: type[AssistantAsk] = AssistantAsk
    link: type[AssistantLink] = AssistantLink
    message: type[AssistantMessageOut] = AssistantMessageOut
    thread: type[AssistantThreadRow] = AssistantThreadRow
    detail: type[AssistantThreadDetail] = AssistantThreadDetail
    threads: type[AssistantThreadsResponse] = AssistantThreadsResponse
    ask: type[AssistantAskResponse] = AssistantAskResponse
    status: type[AssistantStatusBase] = AssistantStatus
