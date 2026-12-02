"""The assistant's model PORT: one call that turns a question into an answer.

keksdose ``adapters/external/assistant_provider.py``'s protocol and answer, and kastlan's
``AssistantProvider``/``AssistantReply``, as one port. The kit ships two adapters:
:class:`~eifi1_server_kit.assistant.corpus_model.CorpusAssistant` (no model: the corpus search
alone, the dev and test default in both apps) and
:class:`~eifi1_server_kit.assistant.gemini.GeminiAssistant` (Gemini on Vertex AI, the
``gemini`` extra). An app with another provider implements :class:`AssistantModel`.

**The model is never asked for a URL.** It names a ``topic_id`` from the corpus index it was
given, and the service resolves that to a route when it renders the answer — so a hallucinated
screen dies at the boundary instead of rendering as a dead link.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple, Protocol

from eifi1_server_kit.assistant.tools import Toolkit

__all__ = [
    "UNAVAILABLE_MODEL",
    "AssistantAnswer",
    "AssistantModel",
    "AssistantModelError",
    "Tokens",
    "ToolsRanError",
    "Turn",
]

#: ``model`` of an answer the model could not give: the corpus search the service fell back
#: to wrote it (both apps' ``"unavailable"``). Its tokens, if the failed call reported any,
#: are priced at the port's :attr:`AssistantModel.model_name`.
UNAVAILABLE_MODEL = "unavailable"

#: ``(input, output)`` tokens as the provider reported them; ``None`` is "unknown", never 0.
type Tokens = tuple[int | None, int | None]


class Turn(NamedTuple):
    """One earlier message of the conversation, oldest first. A tuple, so keksdose's
    ``("user", text)`` pairs are turns as they are."""

    role: Literal["user", "assistant"]
    body: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantAnswer:
    """What one turn produced.

    ``answered=False`` is the honest "I don't know this one" — the signal the operator's list
    of unanswered questions is built from. ``data_question`` says the question was about the
    user's own figures; ``tool_calls`` (:meth:`ToolOutcome.as_log
    <eifi1_server_kit.assistant.tools.ToolOutcome.as_log>` rows, in order) says what was RUN to
    answer it. ``model`` names who wrote it; the tokens are what it was billed.
    """

    text: str
    topic_id: str | None = None
    data_question: bool = False
    answered: bool = True
    model: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    tool_calls: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)


class AssistantModelError(RuntimeError):
    """The model could not answer (a timeout, a refusal at the provider, a reply that is not
    the object). ``tokens`` are what the failed call was billed all the same — an unreadable
    answer still consumed the prompt — ``(None, None)`` where no response came back at all."""

    def __init__(self, message: str, *, tokens: Tokens = (None, None)) -> None:
        super().__init__(message)
        self.tokens: Tokens = tokens


class ToolsRanError(AssistantModelError):
    """The model failed AFTER this turn had already run data tools (keksdose audit F-18).

    Those reads happened: the data ceiling counts them and the answer row is their only
    record, so they ride out on the error. ``headlines`` are the sentences the successful
    tools wrote — the fallback still says what was found — and ``topic_id`` the screen the
    last of them read."""

    def __init__(
        self,
        message: str,
        *,
        tool_calls: Sequence[Mapping[str, Any]],
        headlines: Sequence[str],
        topic_id: str | None,
        tokens: Tokens = (None, None),
    ) -> None:
        super().__init__(message, tokens=tokens)
        self.tool_calls: tuple[Mapping[str, Any], ...] = tuple(tool_calls)
        self.headlines: tuple[str, ...] = tuple(headlines)
        self.topic_id = topic_id


class AssistantModel(Protocol):
    """The port. ``answer`` may raise anything; the service answers from the corpus instead."""

    #: The model its tokens are priced at: also the price of a failed call's tokens.
    @property
    def model_name(self) -> str: ...

    #: Whether a generative model writes the answers (the client says where a question goes),
    #: or the corpus alone.
    @property
    def generative(self) -> bool: ...

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[Turn],
        locale: str,
        toolkit: Toolkit[Any],
    ) -> AssistantAnswer:
        """Answer ``question`` in ``locale`` (the client's, e.g. ``de-CH``), with ``history``
        the conversation's last turns before it, using only ``toolkit``'s tools."""
