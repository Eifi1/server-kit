"""The assistant's coded refusals, each at its status.

keksdose's router answered these as ``HTTPException`` s with the same statuses and sentences;
:func:`~eifi1_server_kit.errors.install_contract_error_handlers` answers :class:`AssistantError`
as ``{"detail": …, "code": …}`` (and the quota's ``limit``).

* ``assistant_disabled`` (404): the install switch is off. Not 403 — a feature an operator
  never enabled does not advertise that it exists.
* ``assistant_not_found`` (404): somebody else's conversation and a made-up id answer alike.
* ``assistant_empty_question`` (400): nothing left after the whitespace.
* ``assistant_demo_refused`` (403): the operator turned the assistant off for demo sessions;
  "not for this kind of account", so the client offers no counter.
* ``assistant_quota`` (429): the day's questions are used up — the person's, or all demos'.

An app whose clients read the sentence alone (keksdose's router answered ``HTTPException`` s)
raises them with ``coded=False`` (the service's ``coded_refusals=False``, 0.35): the same status
and sentence, answered ``{"detail": …}`` alone, as before.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

__all__ = [
    "ASSISTANT_DEMO_REFUSED",
    "ASSISTANT_DISABLED",
    "ASSISTANT_EMPTY_QUESTION",
    "ASSISTANT_NOT_FOUND",
    "ASSISTANT_QUOTA",
    "AssistantError",
    "AssistantErrorCode",
]

ASSISTANT_DISABLED: Final = "assistant_disabled"
ASSISTANT_NOT_FOUND: Final = "assistant_not_found"
ASSISTANT_EMPTY_QUESTION: Final = "assistant_empty_question"
ASSISTANT_DEMO_REFUSED: Final = "assistant_demo_refused"
ASSISTANT_QUOTA: Final = "assistant_quota"

type AssistantErrorCode = Literal[
    "assistant_disabled",
    "assistant_not_found",
    "assistant_empty_question",
    "assistant_demo_refused",
    "assistant_quota",
]

_STATUS: Mapping[str, int] = {
    ASSISTANT_DISABLED: 404,
    ASSISTANT_NOT_FOUND: 404,
    ASSISTANT_EMPTY_QUESTION: 400,
    ASSISTANT_DEMO_REFUSED: 403,
    ASSISTANT_QUOTA: 429,
}

# keksdose's sentences.
_DETAIL: Mapping[str, str] = {
    ASSISTANT_DISABLED: "The help assistant is not available",
    ASSISTANT_NOT_FOUND: "Conversation not found",
    ASSISTANT_EMPTY_QUESTION: "Empty question",
    ASSISTANT_DEMO_REFUSED: "The demo can't use the assistant right now — sign up for a free account "
    "to ask it anything about the app.",
    ASSISTANT_QUOTA: "Daily limit of {limit} questions reached",
}


class AssistantError(Exception):
    """A coded refusal; ``limit`` (the quota's) is in ``extra`` and so on the answer.

    ``coded=False`` (0.35) keeps the code and the limit on the exception, for the app's own
    code, and off the answer: ``{"detail": …}`` alone (``coded`` is what the contract handler
    reads)."""

    #: The code's own, set per instance (:class:`~eifi1_server_kit.auth.AuthError`'s pattern).
    status_code: int = 400

    def __init__(self, code: AssistantErrorCode, *, limit: int | None = None, coded: bool = True) -> None:
        super().__init__(_DETAIL[code].format(limit=limit))
        self.code: AssistantErrorCode = code
        self.status_code = _STATUS[code]
        self.extra: dict[str, int] = {"limit": limit} if limit is not None else {}
        #: Whether the answer carries the code (and ``extra``) beside the sentence.
        self.coded = coded
