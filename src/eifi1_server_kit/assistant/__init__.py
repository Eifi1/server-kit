"""The help assistant (0.34): keksdose's, which kastlan ported, as one package.

* the corpus and its search (:class:`HelpCorpus`, :class:`SearchTuning`, :class:`Topic`) and,
  for the app's generator script, :mod:`eifi1_server_kit.assistant.corpus_build`;
* the model port (:class:`AssistantModel`, :class:`AssistantAnswer`, :class:`Turn`, the
  errors) with its corpus-only adapter :class:`CorpusAssistant`;
* the prompt's per-question half and the reply's reading (:func:`build_prompt`,
  :func:`answer_from_reply`); the app's system prompts as :class:`AssistantPrompts`;
* named data tools (:class:`ToolSpec`, :class:`Toolkit`, :class:`DataAccess`,
  :func:`coerce_arguments`) — the mechanism; the tools and the gate are the app's;
* the token and cost book (:class:`ModelCall`, :class:`ModelPrice`, :class:`PriceBook`) — the
  prices are the app's.
"""

from __future__ import annotations

from eifi1_server_kit.assistant.corpus import CORPUS_VERSION, HelpCorpus, SearchTuning, Topic, fold
from eifi1_server_kit.assistant.corpus_model import CORPUS_MODEL, CorpusAssistant, first_chars, first_sentences
from eifi1_server_kit.assistant.costs import ModelCall, ModelPrice, PriceBook, RecordCall
from eifi1_server_kit.assistant.model import (
    UNAVAILABLE_MODEL,
    AssistantAnswer,
    AssistantModel,
    AssistantModelError,
    Tokens,
    ToolsRanError,
    Turn,
)
from eifi1_server_kit.assistant.prompt import (
    AssistantPrompts,
    answer_from_reply,
    build_prompt,
    coerce_json_object,
    no_data_note,
)
from eifi1_server_kit.assistant.texts import DEFAULT_TEXTS, AssistantTexts
from eifi1_server_kit.assistant.tools import NO_TOOLS, DataAccess, Toolkit, ToolOutcome, ToolSpec, coerce_arguments

__all__ = [
    "CORPUS_MODEL",
    "CORPUS_VERSION",
    "DEFAULT_TEXTS",
    "NO_TOOLS",
    "UNAVAILABLE_MODEL",
    "AssistantAnswer",
    "AssistantModel",
    "AssistantModelError",
    "AssistantPrompts",
    "AssistantTexts",
    "CorpusAssistant",
    "DataAccess",
    "HelpCorpus",
    "ModelCall",
    "ModelPrice",
    "PriceBook",
    "RecordCall",
    "SearchTuning",
    "Tokens",
    "ToolOutcome",
    "ToolSpec",
    "Toolkit",
    "ToolsRanError",
    "Topic",
    "Turn",
    "answer_from_reply",
    "build_prompt",
    "coerce_arguments",
    "coerce_json_object",
    "first_chars",
    "first_sentences",
    "fold",
    "no_data_note",
]
