"""The sentences the assistant says without a model, per language.

The corpus provider and the service's fallback say them (keksdose
``assistant_provider.FakeAssistantProvider`` and ``assistant_service._unreachable``, kastlan
``NO_ANSWER``/``UNAVAILABLE``). The defaults are keksdose's, which name no app; an app
replaces any of them (kastlan's ``no_match`` names Kastlan) and adds its own refusals — one
sentence per :class:`~eifi1_server_kit.assistant.tools.DataAccess` reason, which is the app's
domain (keksdose's sealed household, its guest of a budget). Each row is picked with
:func:`eifi1_server_kit.mail.pick`: the exact tag, its language, then ``de-CH`` → ``de`` → ``en``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from eifi1_server_kit.mail import pick

__all__ = ["DEFAULT_TEXTS", "AssistantTexts"]

type Wording = Mapping[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistantTexts:
    """Every sentence, as ``{locale: text}``; ``{title}`` and ``{found}`` are filled in."""

    #: Nothing in the corpus matches (and an answer that came back empty).
    no_match: Wording = field(
        default_factory=lambda: {
            "en": "I can't find anything about that in the app's help.",
            "de": "Dazu finde ich nichts in der App-Hilfe.",
            "fr": "Je ne trouve rien à ce sujet dans l’aide de l’application.",
            "it": "Non trovo nulla al riguardo nella guida dell’app.",
        }
    )
    #: The model failed and the search found nothing either.
    unreachable: Wording = field(
        default_factory=lambda: {
            "en": "The assistant is unreachable right now — please try again in a moment.",
            "de": "Die Hilfe ist gerade nicht erreichbar — versuchen Sie es gleich noch einmal.",
            "fr": "L’assistant est momentanément indisponible — réessayez dans un instant.",
            "it": "L’assistente al momento non è raggiungibile — riprovi tra poco.",
        }
    )
    #: The model failed; ``{title}`` is the search's best topic, offered as the link.
    unreachable_closest: Wording = field(
        default_factory=lambda: {
            "en": "The assistant is unreachable right now. “{title}” looks like the closest match to your question.",
            "de": "Die Hilfe ist gerade nicht erreichbar. Das Thema „{title}“ passt vermutlich zu Ihrer Frage.",
            "fr": "L’assistant est momentanément indisponible. Le sujet « {title} » correspond "
            "probablement à votre question.",
            "it": "L’assistente al momento non è raggiungibile. L’argomento “{title}” corrisponde "
            "probabilmente alla Sua domanda.",
        }
    )
    #: The model failed after its tools ran; ``{found}`` is what they found.
    unreachable_found: Wording = field(
        default_factory=lambda: {
            "en": "The assistant is unreachable right now, but it had already found this: {found}",
            "de": "Die Hilfe ist gerade nicht erreichbar, hat aber bereits Folgendes gefunden: {found}",
            "fr": "L’assistant est momentanément indisponible, mais il avait déjà trouvé ceci : {found}",
            "it": "L’assistente al momento non è raggiungibile, ma aveva già trovato questo: {found}",
        }
    )
    #: The corpus provider ran a tool and it failed.
    tool_failed: Wording = field(
        default_factory=lambda: {
            "en": "I couldn't look that up just now.",
            "de": "Das konnte ich gerade nicht nachschlagen.",
            "fr": "Je n’ai pas pu consulter cela pour le moment.",
            "it": "Non sono riuscito a consultarlo in questo momento.",
        }
    )
    #: A data question the corpus provider cannot answer, when no reason has its own sentence.
    no_data: Wording = field(
        default_factory=lambda: {
            "en": "I can't see your data.",
            "de": "Ich kann Ihre Daten nicht sehen.",
            "fr": "Je ne peux pas voir vos données.",
            "it": "Non posso vedere i Suoi dati.",
        }
    )
    #: …followed by where the figure lives (``{title}``: a report or page topic)…
    figure_lives_on: Wording = field(
        default_factory=lambda: {
            "en": " That number lives on “{title}”.",
            "de": " Die Zahl steht auf „{title}“.",
            "fr": " Ce chiffre se trouve sur « {title} ».",
            "it": " Questo numero si trova in “{title}”.",
        }
    )
    #: …or that the search found no such screen.
    figure_unknown: Wording = field(
        default_factory=lambda: {
            "en": " I'm not sure which screen holds that one.",
            "de": " Ich weiss leider nicht, wo diese Zahl steht.",
            "fr": " Je ne sais pas sur quel écran se trouve ce chiffre.",
            "it": " Non so in quale schermata si trovi questo numero.",
        }
    )
    #: The app's sentence per refusal reason, in place of ``no_data``.
    refusals: Mapping[str, Wording] = field(default_factory=dict)

    def say(self, wording: Wording, locale: str | None, **values: str) -> str:
        """``wording`` in ``locale``, its placeholders filled in."""
        text = pick(locale, wording)
        return text.format(**values) if values else text

    def refusal(self, reason: str | None, locale: str | None) -> str:
        """The refusal reason's sentence, or ``no_data``."""
        return self.say(self.refusals.get(reason or "", self.no_data), locale)


#: keksdose's sentences.
DEFAULT_TEXTS = AssistantTexts()
