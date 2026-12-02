"""The model port answered from the corpus alone: no network, no bill, no model.

keksdose ``assistant_provider.FakeAssistantProvider`` and kastlan's ``FakeAssistantProvider``,
the default in both apps: dev boxes and the whole test suite run the real service, storage,
quota and tool paths without a key — and it is deliberately good enough to be useful, since "a
fair slice of 'where do I find X' is already answered by the settings search" (#208).

* A question about the app: the best hit that shares a distinctive word with the question,
  its body's opening; "I can't find anything" when none does. A keyword score is not relevance
  (dev#559: a card won on grammar words alone), so a hit sharing none of the question's
  :meth:`~eifi1_server_kit.assistant.corpus.HelpCorpus.informative_tokens` is passed over.
* A data question (the app's ``is_data_question``; without one, none is): with tools granted,
  the tool the app's ``pick_tool`` names runs and its headline is the answer; without, the
  refusal's sentence and the screen where the figure lives — the best-ranked ``report`` or
  ``page`` among a wider set of hits, since a screen ranks low on words.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

from eifi1_server_kit.assistant.corpus import HelpCorpus, Topic
from eifi1_server_kit.assistant.model import AssistantAnswer, Turn
from eifi1_server_kit.assistant.texts import DEFAULT_TEXTS, AssistantTexts
from eifi1_server_kit.assistant.tools import NO_TOOLS, Toolkit

__all__ = ["CORPUS_MODEL", "CorpusAssistant", "first_chars", "first_sentences"]

#: ``model`` of its answers (keksdose's): no tokens, so the price book never prices one.
CORPUS_MODEL = "corpus-search"

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def first_chars(count: int = 400) -> Callable[[Topic], str]:
    """An excerpt: the body's first ``count`` characters, whitespace collapsed (keksdose)."""

    def excerpt(topic: Topic) -> str:
        return " ".join(topic.body.split())[:count].strip()

    return excerpt


def first_sentences(count: int = 2) -> Callable[[Topic], str]:
    """An excerpt: the body's first ``count`` sentences, else the title (kastlan)."""

    def excerpt(topic: Topic) -> str:
        return " ".join(_SENTENCE_END.split(topic.body.strip())[:count]) or topic.title

    return excerpt


class CorpusAssistant:
    """:class:`~eifi1_server_kit.assistant.model.AssistantModel` from the corpus alone."""

    model_name = CORPUS_MODEL
    generative = False

    def __init__(
        self,
        corpus: HelpCorpus,
        *,
        texts: AssistantTexts = DEFAULT_TEXTS,
        excerpt: Callable[[Topic], str] | None = None,
        is_data_question: Callable[[str], bool] | None = None,
        pick_tool: Callable[[str], str] | None = None,
        hits: int = 6,
        figure_hits: int = 12,
        figure_kinds: Sequence[str] = ("report", "page"),
    ) -> None:
        self.corpus = corpus
        self.texts = texts
        self.excerpt = excerpt or first_chars()
        self.is_data_question = is_data_question
        self.pick_tool = pick_tool
        self.hits = hits
        self.figure_hits = figure_hits
        self.figure_kinds = tuple(figure_kinds)

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[Turn],
        locale: str,
        toolkit: Toolkit[Any] = NO_TOOLS,
    ) -> AssistantAnswer:
        if self.is_data_question is not None and self.is_data_question(question):
            if toolkit.enabled and self.pick_tool is not None:
                return await self._from_tool(self.pick_tool(question), locale, toolkit)
            return self._refusal(question, locale, toolkit.reason)
        top = self.best_relevant(question, self.corpus.search(question, locale, limit=self.hits), locale)
        if top is None:
            return AssistantAnswer(text=self.texts.say(self.texts.no_match, locale), answered=False, model=CORPUS_MODEL)
        return AssistantAnswer(text=self.excerpt(top), topic_id=top.id, model=CORPUS_MODEL)

    def best_relevant(self, question: str, hits: Sequence[Topic], locale: str) -> Topic | None:
        """The best hit sharing a distinctive word with the question; the top hit when the
        question has no distinctive word to test ("what is a budget"); ``None`` otherwise."""
        if not hits:
            return None
        distinctive = self.corpus.informative_tokens(question, locale)
        if not distinctive:
            return hits[0]
        return next((t for t in hits if any(token in t.folded_blob for token in distinctive)), None)

    def _refusal(self, question: str, locale: str, reason: str | None) -> AssistantAnswer:
        wide = self.corpus.search(question, locale, limit=self.figure_hits)
        target = next((t for t in wide if t.kind in self.figure_kinds), None)
        where = (
            self.texts.say(self.texts.figure_lives_on, locale, title=target.title)
            if target
            else self.texts.say(self.texts.figure_unknown, locale)
        )
        return AssistantAnswer(
            text=self.texts.refusal(reason, locale) + where,
            topic_id=target.id if target else None,
            data_question=True,
            answered=target is not None,
            model=CORPUS_MODEL,
        )

    async def _from_tool(self, name: str, locale: str, toolkit: Toolkit[Any]) -> AssistantAnswer:
        outcome = await toolkit.run(name, {})
        if not outcome.ok:
            return AssistantAnswer(
                text=self.texts.say(self.texts.tool_failed, locale),
                data_question=True,
                answered=False,
                model=CORPUS_MODEL,
                tool_calls=(outcome.as_log(),),
            )
        return AssistantAnswer(
            text=outcome.headline,
            topic_id=outcome.topic_id,
            data_question=True,
            answered=bool(outcome.headline),
            model=CORPUS_MODEL,
            tool_calls=(outcome.as_log(),),
        )
