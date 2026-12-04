"""The help assistant (0.34): keksdose's, which kastlan ported, as one package.

Ask a question, get an answer about the APP and the screen that holds it — from a help corpus
the app generates from its own frontend, through a model behind a port, within daily ceilings,
the turns stored in the app's tables and their cost in its ledger.

* the corpus and its search (:class:`HelpCorpus`, :class:`SearchTuning`, :class:`Topic`) and,
  for the app's generator script, :mod:`eifi1_server_kit.assistant.corpus_build`;
* the model port (:class:`AssistantModel`, :class:`AssistantAnswer`, :class:`Turn`, the
  errors) with its corpus-only adapter :class:`CorpusAssistant`; the Gemini adapter is
  ``eifi1_server_kit.assistant.gemini`` (the ``gemini`` extra), not re-exported;
* the prompt's per-question half and the reply's reading (:func:`build_prompt`,
  :func:`answer_from_reply`); the app's system prompts as :class:`AssistantPrompts`;
* named data tools (:class:`ToolSpec`, :class:`Toolkit`, :class:`DataAccess`,
  :func:`coerce_arguments`) — the mechanism; the tools and the gate are the app's;
* the token and cost book (:class:`ModelCall`, :class:`ModelPrice`, :class:`PriceBook`) — the
  prices are the app's;
* the ports (:class:`AssistantStore`, :class:`AssistantLedger`), the service
  (:class:`AssistantService`), the wire shapes and the coded refusals.

The routes are ``eifi1_server_kit.assistant.router.assistant_router`` (the ``fastapi`` extra);
the fakes are ``eifi1_server_kit.assistant.testing``. Neither is re-exported.
"""

from __future__ import annotations

from eifi1_server_kit.assistant.corpus import CORPUS_VERSION, HelpCorpus, SearchTuning, Topic, fold
from eifi1_server_kit.assistant.corpus_model import CORPUS_MODEL, CorpusAssistant, first_chars, first_sentences
from eifi1_server_kit.assistant.costs import ModelCall, ModelPrice, PriceBook, RecordCall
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
    Tokens,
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
from eifi1_server_kit.assistant.prompt import (
    AssistantPrompts,
    answer_from_reply,
    build_prompt,
    coerce_json_object,
    no_data_note,
)
from eifi1_server_kit.assistant.schemas import (
    MAX_QUESTION,
    AssistantAsk,
    AssistantAskResponse,
    AssistantLink,
    AssistantMessageOut,
    AssistantStatus,
    AssistantStatusBase,
    AssistantThreadDetail,
    AssistantThreadRow,
    AssistantThreadsResponse,
    AssistantWire,
)
from eifi1_server_kit.assistant.service import (
    HANDOFF_TURNS,
    AskResult,
    AssistantLimits,
    AssistantService,
    AssistantUser,
    delete_expired_conversations,
    transcript_for,
)
from eifi1_server_kit.assistant.texts import DEFAULT_TEXTS, AssistantTexts
from eifi1_server_kit.assistant.tools import NO_TOOLS, DataAccess, Toolkit, ToolOutcome, ToolSpec, coerce_arguments

__all__ = [
    "ASSISTANT_DEMO_REFUSED",
    "ASSISTANT_DISABLED",
    "ASSISTANT_EMPTY_QUESTION",
    "ASSISTANT_NOT_FOUND",
    "ASSISTANT_QUOTA",
    "CORPUS_MODEL",
    "CORPUS_VERSION",
    "DEFAULT_TEXTS",
    "HANDOFF_TURNS",
    "MAX_QUESTION",
    "NO_TOOLS",
    "ROLE_ASSISTANT",
    "ROLE_USER",
    "UNAVAILABLE_MODEL",
    "AskResult",
    "AssistantAnswer",
    "AssistantAsk",
    "AssistantAskResponse",
    "AssistantError",
    "AssistantErrorCode",
    "AssistantLedger",
    "AssistantLimits",
    "AssistantLink",
    "AssistantMessageOut",
    "AssistantMessageRecord",
    "AssistantModel",
    "AssistantModelError",
    "AssistantPrompts",
    "AssistantService",
    "AssistantStatus",
    "AssistantStatusBase",
    "AssistantStore",
    "AssistantTexts",
    "AssistantThreadDetail",
    "AssistantThreadRecord",
    "AssistantThreadRow",
    "AssistantThreadsResponse",
    "AssistantUser",
    "AssistantWire",
    "CorpusAssistant",
    "DataAccess",
    "ExpiringAssistantStore",
    "HelpCorpus",
    "ModelCall",
    "ModelPrice",
    "NewMessage",
    "PriceBook",
    "RecordCall",
    "SearchTuning",
    "ThreadId",
    "Tokens",
    "ToolOutcome",
    "ToolSpec",
    "Toolkit",
    "ToolsRanError",
    "Topic",
    "Turn",
    "UsageEntry",
    "answer_from_reply",
    "build_prompt",
    "coerce_arguments",
    "coerce_json_object",
    "delete_expired_conversations",
    "first_chars",
    "first_sentences",
    "fold",
    "no_data_note",
    "transcript_for",
]
