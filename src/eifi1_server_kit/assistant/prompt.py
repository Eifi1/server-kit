"""The request a model is sent, and the reply read back — for any generative adapter.

keksdose ``assistant_provider.build_prompt``/``_from_model_json`` and kastlan's
``build_prompt``/``parse_reply``, as one layout (keksdose's). The SYSTEM prompts are the app's:
what the app is, what the model may not do, the JSON it answers with — :class:`AssistantPrompts`
carries them, and the per-reason notes a turn without tools adds (keksdose's sealed household,
its guest of a budget). The kit writes only the per-question half::

    HELP TOPICS (id | title | screen)       every topic, so a missed wording can still be routed
    TOPIC DETAIL                            the few the search found, in full
    EARLIER IN THIS CONVERSATION            the last turns
    WHY YOU HAVE NO DATA FUNCTIONS THIS TURN  the refusal's note, when there is one
    QUESTION (answer in the user's language, locale=de-CH)

and reads the reply ``{"answer", "topic_id", "data_question", "answered"}`` distrusting every
field: a ``topic_id`` the corpus does not have is dropped, an empty answer is not answered.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from eifi1_server_kit.assistant.corpus import HelpCorpus
from eifi1_server_kit.assistant.model import AssistantAnswer, Tokens, Turn
from eifi1_server_kit.mail import pick

__all__ = ["AssistantPrompts", "answer_from_reply", "build_prompt", "coerce_json_object", "no_data_note"]

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantPrompts:
    """The app's instructions to the model."""

    #: The system prompt of a turn without tools: what the app is, what the model knows (the
    #: topics), that it cannot see the user's data, and the JSON object it answers with.
    system: str
    #: The system prompt of a turn that WAS granted tools — a separate text, not a paragraph
    #: appended: "you cannot see the data" beside a balance function is how an assistant
    #: apologises while quoting a figure. ``None``: the app grants no tools.
    system_with_tools: str | None = None
    #: Per refusal reason, the instruction a turn without tools gets, ``{locale: text}``.
    no_data_notes: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


def no_data_note(reason: str | None, locale: str, notes: Mapping[str, Mapping[str, str]]) -> str:
    """The instruction block for a turn whose tool set came back empty, or ``""``."""
    wording = notes.get(reason or "")
    if not wording:
        return ""
    return "\n".join(["", "WHY YOU HAVE NO DATA FUNCTIONS THIS TURN", pick(locale, wording)])


def build_prompt(
    corpus: HelpCorpus,
    question: str,
    history: Sequence[Turn],
    locale: str,
    *,
    note: str = "",
    context_topics: int = 5,
    index_links: bool = True,
) -> str:
    """The per-question half of the request (keksdose's layout): the topic index, the topics
    that matched in full, the recent turns, the note, and the question."""
    hits = corpus.search(question, locale, limit=context_topics)
    header = "HELP TOPICS (id | title | screen)" if index_links else "HELP TOPICS (id | title)"
    parts = [header, *corpus.index_lines(locale, links=index_links), "", "TOPIC DETAIL"]
    if hits:
        for topic in hits:
            parts.append(f"--- {topic.id} — {topic.title} ({topic.link})")
            parts.append(topic.body.strip())
    else:
        # The index above still lets the model route it; saying so beats a bare header.
        parts.append("(no topic matched the wording of this question)")
    if history:
        parts += ["", "EARLIER IN THIS CONVERSATION"]
        parts += [f"{'User' if turn.role == 'user' else 'Assistant'}: {turn.body}" for turn in history]
    if note:
        parts.append(note)
    parts += ["", f"QUESTION (answer in the user's language, locale={locale})", question.strip()]
    return "\n".join(parts)


def coerce_json_object(text: str) -> Any:
    """The first JSON value of a reply: the whole text, else its outermost ``{…}`` — a model
    that fences its object or trails a sentence is forgiven. Raises ``json.JSONDecodeError``."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_OBJECT_RE.search(text)
        if not match:
            raise
        return json.loads(match.group(0))


def answer_from_reply(
    reply: Mapping[str, Any],
    *,
    model: str,
    tokens: Tokens,
    known_topic: Callable[[str], bool],
) -> AssistantAnswer:
    """The model's object as an answer. ``answered`` defaults to true for an object that
    omits it but has an answer (keksdose's reading; kastlan's defaulted to false), and is
    false for an empty answer; a ``topic_id`` ``known_topic`` refuses becomes ``None``."""
    text = str(reply.get("answer") or "").strip()
    raw_topic = reply.get("topic_id")
    topic_id = str(raw_topic) if raw_topic is not None else None
    if topic_id is not None and not known_topic(topic_id):
        topic_id = None
    return AssistantAnswer(
        text=text,
        topic_id=topic_id,
        data_question=bool(reply.get("data_question")),
        answered=bool(reply.get("answered", True)) and bool(text),
        model=model,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )
