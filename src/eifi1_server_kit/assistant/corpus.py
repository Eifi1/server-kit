"""The help corpus the assistant answers from, and the keyword search over it.

keksdose ``domain/services/help_corpus_service.py`` (live feedback #208, the canon) and
kastlan's port of it, ``kastlan/domain/services/help_corpus_service.py``, as one class. The
corpus is a JSON document each app generates from its frontend's own registries (its nav,
its settings catalogue, its tours, its help strings — the app's script, with the helpers in
:mod:`eifi1_server_kit.assistant.corpus_build`) and checks in::

    {"version": 1, "locales": ["en", "de", …],
     "topics": [{"id": "setting.twofactor", "kind": "setting", "route": "/settings/security",
                 "anchor": "settings-security-card", "tour_id": null, "roles": [],
                 "title": {"en": …}, "keywords": {"en": [...]}, "body": {"en": …}}]}

**It holds no user data, and there is no path from here to any.** That is the help half's
safety property: a topic quoted from this file can at worst make a jailbroken model wrong
about the app. Data reaches a model only through the named tools of
:mod:`eifi1_server_kit.assistant.tools`, never through this module.

**Why the search lives beside the corpus.** Two callers must agree on it: the prompt, which
quotes the few topics a question is about, and the answer without a model (the corpus
provider, and the fallback when the model fails). Substring rather than fuzzy: on a list this
small, fuzzy matching mostly produces confident-looking wrong answers. Titles and keywords
weigh more than the body; a body hit is scaled down by the body's length so a long page can't
win on a common word; the longest rare phrase of the question earns a bonus (dev#559).

kastlan tuned the same search three ways; :class:`SearchTuning` carries them, keksdose's
values the default: ``short_tokens`` (``{"qr"}``), ``kind_weights`` (``{"tour": 0.75}``: a
tour says more words about a screen than the screen's topic), ``infix_min`` (5: a shorter
token matches only at a word's start, so "tun" misses "buchhaltung") and
``drop_common_tokens`` (a token in more than a quarter of the topics counts for nothing).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

__all__ = [
    "CORPUS_VERSION",
    "HelpCorpus",
    "SearchTuning",
    "Topic",
    "fold",
]

#: The corpus document's format, ``version`` in the JSON.
CORPUS_VERSION = 1

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_NGRAM_WORD_RE = re.compile(r"[a-z0-9]+")


def fold(text: str) -> str:
    """Lowercase without accents, so "Ausgaben" meets "ausgaben" and "état" meets "etat"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchTuning:
    """The search's weights and rules. The defaults are keksdose's (``help_corpus_service``)."""

    #: The whole question, verbatim, in a topic's title.
    phrase: float = 12.0
    #: A token in the title.
    title: float = 5.0
    #: A token equal to a keyword (half of it for a token inside one).
    keyword: float = 4.0
    #: A body hit, counted once per token and scaled by ``body_pivot / (body_pivot + len(body))``.
    body: float = 3.0
    body_pivot: float = 600.0
    #: The longest rare phrase of 2–``ngram_max_words`` words (at least ``ngram_min_chars``) in
    #: a title or body, fading to nothing as it nears ``common_share`` of the topics (dev#559).
    #: Below :attr:`title`, so a phrase reinforces a ranking and never overrules one.
    ngram: float = 4.0
    ngram_min_chars: int = 8
    ngram_max_words: int = 4
    #: A phrase (or, with ``drop_common_tokens``, a token) in more than this share of the
    #: topics is boilerplate: rarity rather than a stopword list per language.
    common_share: float = 0.25
    #: Shorter tokens are grammar ("of", "der") unless they hold a digit ("2fa") or are listed
    #: in ``short_tokens`` (kastlan's ``{"qr"}``).
    min_token: int = 3
    short_tokens: frozenset[str] = frozenset()
    #: A factor on a kind's score (kastlan: ``{"tour": 0.75}``).
    kind_weights: Mapping[str, float] = field(default_factory=dict)
    #: A token shorter than this matches only at a word's start; 0 (keksdose) matches it anywhere.
    infix_min: int = 0
    #: Drop the tokens in more than ``common_share`` of the topics before scoring (kastlan).
    drop_common_tokens: bool = False


@dataclass(frozen=True, slots=True)
class Topic:
    """One thing the app can explain, in one language.

    Flattened to a locale when the corpus is read: every consumer works in the reader's
    language. ``roles`` empty is every reader; a link to a topic with roles is offered only to
    a reader holding one of them (kastlan's admin pages), its text to anyone.
    """

    id: str
    kind: str
    route: str
    title: str
    body: str = ""
    keywords: tuple[str, ...] = ()
    anchor: str | None = None
    tour_id: str | None = None
    roles: tuple[str, ...] = ()
    #: The corpus's ``tour_query`` (see :class:`HelpCorpus`), so :attr:`link` needs no corpus.
    tour_query: str | None = field(default=None, repr=False, compare=False)
    # The folded forms the search reads, built once rather than on every question (keksdose CM-5).
    folded_title: str = field(init=False, repr=False, compare=False)
    folded_keywords: tuple[str, ...] = field(init=False, repr=False, compare=False)
    folded_body: str = field(init=False, repr=False, compare=False)
    #: Title, keywords and body in one string: "does this topic say X at all".
    folded_blob: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "folded_title", fold(self.title))
        object.__setattr__(self, "folded_keywords", tuple(fold(k) for k in self.keywords))
        object.__setattr__(self, "folded_body", fold(self.body))
        object.__setattr__(self, "folded_blob", fold(f"{self.title} {' '.join(self.keywords)} {self.body}"))

    @property
    def link(self) -> str:
        """Where to send somebody: the route, with ``?focus=<anchor>`` when the topic is a
        card on its page (ui-kit settings §3.4), or ``?<tour_query>=<tour_id>`` for a tour
        when the corpus names a ``tour_query`` (kastlan's ``?tour=``)."""
        if self.tour_id and self.tour_query:
            return f"{self.route}?{self.tour_query}={self.tour_id}"
        if self.anchor:
            return f"{self.route}?focus={self.anchor}"
        return self.route


class HelpCorpus:
    """The corpus document, read per locale and searched.

    ``default_locale`` is the language a locale the corpus does not carry falls back to, and
    the one a missing title or body falls back to (keksdose ``en``, kastlan ``de-CH``). A
    requested locale resolves exactly, then by its language (``de-CH`` finds keksdose's
    ``de``, ``de`` finds kastlan's ``de-CH``), then to the default — BEFORE anything is cached,
    so a client-supplied locale can never fill the cache with copies of the default
    (keksdose B6-6).
    """

    def __init__(
        self,
        document: Mapping[str, Any],
        *,
        default_locale: str = "en",
        tuning: SearchTuning | None = None,
        tour_query: str | None = None,
    ) -> None:
        if document.get("version") != CORPUS_VERSION:
            raise ValueError(f"a help corpus is version {CORPUS_VERSION}: {document.get('version')!r}")
        self.locales: tuple[str, ...] = tuple(document["locales"])
        if default_locale not in self.locales:
            raise ValueError(f"the default locale {default_locale!r} is not in the corpus: {self.locales}")
        self.default_locale = default_locale
        self.tuning = tuning or SearchTuning()
        self.tour_query = tour_query
        self._rows: tuple[Mapping[str, Any], ...] = tuple(document["topics"])
        self._topics: dict[str, tuple[Topic, ...]] = {}
        self._by_id: dict[str, dict[str, Topic]] = {}
        #: Every topic id, in every locale alike.
        self.ids: frozenset[str] = frozenset(str(row["id"]) for row in self._rows)

    @classmethod
    def from_file(cls, source: Path | Traversable, **options: Any) -> HelpCorpus:
        """Read a checked-in corpus: a path, or package data
        (``importlib.resources.files("app.data").joinpath("help_corpus.json")``, keksdose's
        way, which holds however the app is installed)."""
        return cls(json.loads(source.read_text(encoding="utf-8")), **options)

    # -- reading ----------------------------------------------------------------------------

    def locale_of(self, locale: str | None) -> str:
        """The corpus locale for a UI locale: exact, then by language, then the default."""
        if locale in self.locales:
            return locale
        language = (locale or "").split("-", 1)[0].lower()
        return next((code for code in self.locales if code.split("-", 1)[0].lower() == language), self.default_locale)

    def topics(self, locale: str | None) -> tuple[Topic, ...]:
        """Every topic in ``locale``; a missing title or body reads the default locale's."""
        resolved = self.locale_of(locale)
        cached = self._topics.get(resolved)
        if cached is None:
            cached = tuple(self._topic(row, resolved) for row in self._rows)
            self._topics[resolved] = cached
            self._by_id[resolved] = {topic.id: topic for topic in cached}
        return cached

    def topic(self, topic_id: str, locale: str | None) -> Topic | None:
        """The topic ``topic_id`` names, or ``None`` for an id the corpus no longer has."""
        self.topics(locale)
        return self._by_id[self.locale_of(locale)].get(topic_id)

    def _topic(self, row: Mapping[str, Any], locale: str) -> Topic:
        default = self.default_locale
        title: Mapping[str, str] = row.get("title") or {}
        body: Mapping[str, str] = row.get("body") or {}
        keywords: Mapping[str, Sequence[str]] = row.get("keywords") or {}
        return Topic(
            id=str(row["id"]),
            kind=str(row["kind"]),
            route=str(row["route"]),
            title=title.get(locale) or title.get(default, ""),
            body=body.get(locale) or body.get(default, ""),
            keywords=tuple(keywords.get(locale) or ()),
            anchor=row.get("anchor") or None,
            tour_id=row.get("tour_id") or None,
            roles=tuple(row.get("roles") or ()),
            tour_query=self.tour_query,
        )

    def index_lines(self, locale: str | None, *, links: bool = True) -> list[str]:
        """One line per topic for the prompt's table of contents — ``id | title | link``
        (keksdose), or ``id | title`` without ``links`` (kastlan). Every topic, so the model
        can route a question whose wording the search missed ("why is my money red")."""
        if links:
            return [f"{t.id} | {t.title} | {t.link}" for t in self.topics(locale)]
        return [f"{t.id} | {t.title}" for t in self.topics(locale)]

    # -- searching --------------------------------------------------------------------------

    def tokenize(self, text: str) -> list[str]:
        """The question's words, folded; short ones only with a digit or when listed."""
        tuning = self.tuning
        return [
            token
            for token in _WORD_RE.findall(fold(text))
            if len(token) >= tuning.min_token or token in tuning.short_tokens or any(ch.isdigit() for ch in token)
        ]

    def _hit(self, token: str, text: str) -> bool:
        if len(token) >= self.tuning.infix_min:
            return token in text
        return re.search(rf"(?<!\w){re.escape(token)}", text) is not None

    def _ngrams(self, folded: str) -> list[str]:
        """Contiguous 2..``ngram_max_words``-word phrases of the folded question, from the
        string rather than from :meth:`tokenize`, which would drop "to" from "ready to assign"."""
        words = _NGRAM_WORD_RE.findall(folded)
        out: list[str] = []
        for n in range(2, self.tuning.ngram_max_words + 1):
            for i in range(len(words) - n + 1):
                gram = " ".join(words[i : i + n])
                if len(gram) >= self.tuning.ngram_min_chars:
                    out.append(gram)
        return out

    def informative_tokens(self, query: str, locale: str | None) -> set[str]:
        """The question's tokens that narrow the corpus down: in at most ``common_share`` of
        the topics. A "match" on "budget" or "die" alone is not evidence of anything — the
        corpus provider tells a real hit from shared grammar with these."""
        topics = self.topics(locale)
        if not topics:
            return set()
        cut = self.tuning.common_share * len(topics)
        return {
            token
            for token in set(self.tokenize(query))
            if sum(1 for t in topics if self._hit(token, t.folded_blob)) <= cut
        }

    def search(self, query: str, locale: str | None, limit: int = 6) -> list[Topic]:
        """The topics ``query`` is about, best first; empty when nothing matches."""
        tuning = self.tuning
        tokens = self.tokenize(query)
        if not tokens:
            return []
        phrase = fold(query.strip())
        topics = self.topics(locale)
        cut = tuning.common_share * len(topics) or 1.0
        grams: list[tuple[str, int]] = []
        # Longest first: the loop below takes the FIRST that matches as the topic's phrase.
        for gram in sorted(self._ngrams(phrase), key=len, reverse=True):
            df = sum(1 for t in topics if gram in t.folded_title or gram in t.folded_body)
            # 0 is "nothing says this"; above the cut is boilerplate. Both score nothing.
            if 0 < df <= cut:
                grams.append((gram, df))
        if tuning.drop_common_tokens:
            tokens = [token for token in tokens if sum(1 for t in topics if self._hit(token, t.folded_blob)) <= cut]
            if not tokens and not grams:
                return []
        scored: list[tuple[float, Topic]] = []
        for topic in topics:
            title, body = topic.folded_title, topic.folded_body
            score = tuning.phrase if len(phrase) >= tuning.min_token and phrase in title else 0.0
            body_hits = 0
            for token in tokens:
                if self._hit(token, title):
                    score += tuning.title
                if token in topic.folded_keywords:
                    score += tuning.keyword
                elif any(self._hit(token, k) for k in topic.folded_keywords):
                    score += tuning.keyword / 2
                # Once per token: a body that repeats a word is longer, not more relevant.
                if self._hit(token, body):
                    body_hits += 1
            score += tuning.body * body_hits * (tuning.body_pivot / (tuning.body_pivot + len(body)))
            # Only the longest rare phrase: the windows inside it are the same evidence again.
            score += next(
                (tuning.ngram * (1.0 - df / cut) for gram, df in grams if gram in title or gram in body),
                0.0,
            )
            score *= tuning.kind_weights.get(topic.kind, 1.0)
            if score > 0:
                scored.append((score, topic))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [topic for _, topic in scored[:limit]]
