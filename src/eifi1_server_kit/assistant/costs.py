"""The token and cost book: what a model call is recorded as, and what it cost.

keksdose ``infrastructure/metrics.py`` (``ModelPrice``, ``PRICE_BOOK``, ``price_per_mtok``,
``ai_cost_usd``, ``record_ai_call``'s arguments) — the arithmetic, not the prices. **The
models and their prices are the app's configuration**: keksdose's book (its Gemini models,
their list prices per million tokens on its ``eu`` endpoint, 3.8-flash's step on 2027-01-01)
moves into a :class:`PriceBook` it builds, and its fallback setting
(``ai_cost_usd_per_mtok_*``) becomes the book's ``fallback``.

**Every figure is an ESTIMATE** at list prices; the provider's bill is the source of truth,
and a report that shows one says so. A call is priced at its own model on its own day: a
window across a price step is the sum of two prices, not today's applied backwards.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import pairwise

__all__ = ["ModelCall", "ModelPrice", "PriceBook", "RecordCall"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCall:
    """One model request, as an adapter reports it to the app's metrics (keksdose's
    ``metrics.record_ai_call(**fields)``). A retry is a call of its own: it was billed."""

    #: The surface: ``assistant`` here; keksdose's scanners say ``invoice``, ``statement``.
    kind: str
    #: ``vertex`` for :class:`~eifi1_server_kit.assistant.gemini.GeminiAssistant`.
    provider: str
    model: str
    #: ``ok`` · ``timeout`` · ``error`` · ``truncated`` · ``empty`` · ``parse_error``.
    outcome: str
    duration_s: float
    input_tokens: int | None = None
    output_tokens: int | None = None


#: The app's recorder of a :class:`ModelCall` (its metrics). It must not raise.
type RecordCall = Callable[[ModelCall], None]


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """A model's list price in USD per million tokens, in force from ``since`` on."""

    since: date
    per_mtok_input: float
    per_mtok_output: float


class PriceBook:
    """The app's prices by model id, each a run of :class:`ModelPrice` steps, oldest first::

        PRICES = PriceBook(
            {"gemini-3.8-flash": (ModelPrice(date.min, 0.825, 4.125), ModelPrice(date(2027, 1, 1), 1.65, 8.25))},
            fallback=lambda: (settings.ai_cost_usd_per_mtok_input, settings.ai_cost_usd_per_mtok_output),
        )
        PRICES.cost_usd(1200, 300, model="gemini-3.8-flash")

    A model the book does not know, or none (the corpus provider), is priced at ``fallback``
    — a pair, or a callable read at every call so an operator's setting applies without a
    deploy. Retired models stay in the book, so the rows they wrote keep their cost. ``today``
    is the day a call without ``on`` is priced on (UTC).
    """

    def __init__(
        self,
        prices: Mapping[str, Sequence[ModelPrice]],
        *,
        fallback: tuple[float, float] | Callable[[], tuple[float, float]] = (0.0, 0.0),
        today: Callable[[], date] | None = None,
    ) -> None:
        for model, steps in prices.items():
            if not steps:
                raise ValueError(f"{model}: a price book entry needs at least one price")
            if any(later.since <= earlier.since for earlier, later in pairwise(steps)):
                raise ValueError(f"{model}: the prices run oldest first, one per day")
            if any(step.per_mtok_input < 0 or step.per_mtok_output < 0 for step in steps):
                raise ValueError(f"{model}: a price is never negative")
        self.prices: dict[str, tuple[ModelPrice, ...]] = {model: tuple(steps) for model, steps in prices.items()}
        self._fallback = fallback
        self._today = today or (lambda: datetime.now(UTC).date())

    def per_mtok(self, model: str | None, *, on: date | None = None) -> tuple[float, float]:
        """``(input, output)`` USD per million tokens for ``model`` on ``on``: the newest step
        whose ``since`` has come (the first before any has)."""
        steps = self.prices.get(model or "")
        if steps is None:
            return self._fallback if isinstance(self._fallback, tuple) else self._fallback()
        day = on or self._today()
        price = next((step for step in reversed(steps) if step.since <= day), steps[0])
        return price.per_mtok_input, price.per_mtok_output

    def cost_usd(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        *,
        model: str | None,
        on: date | None = None,
    ) -> float:
        """Token counts as an ESTIMATED cost in USD; ``None`` counts nothing."""
        price_input, price_output = self.per_mtok(model, on=on)
        cost = 0.0
        if input_tokens:
            cost += input_tokens / 1_000_000 * price_input
        if output_tokens:
            cost += output_tokens / 1_000_000 * price_output
        return cost
