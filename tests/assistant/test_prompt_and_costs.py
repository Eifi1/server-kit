"""The per-question prompt, the reply's reading, the price book and the texts."""

from __future__ import annotations

import json
from datetime import date

import pytest

from eifi1_server_kit.assistant import (
    DEFAULT_TEXTS,
    AssistantTexts,
    ModelPrice,
    PriceBook,
    Turn,
    answer_from_reply,
    build_prompt,
    coerce_json_object,
    no_data_note,
)
from tests.assistant.corpus_document import corpus

NOTES = {"sealed": {"en": "The data is sealed.", "de": "Die Daten sind versiegelt."}}


def test_the_prompt_carries_the_index_the_hits_the_history_the_note_and_the_question() -> None:
    history = [Turn("user", "Where is 2fa?"), Turn("assistant", "Under Security.")]
    note = no_data_note("sealed", "de-CH", NOTES)
    prompt = build_prompt(corpus(), "  how do I turn on 2fa ", history, "de-CH", note=note, context_topics=1)
    lines = prompt.splitlines()
    assert lines[0] == "HELP TOPICS (id | title | screen)"
    assert "setting.twofactor | Zwei-Faktor-Authentisierung | /settings/security?focus=settings-security-card" in lines
    assert (
        "--- setting.twofactor — Zwei-Faktor-Authentisierung (/settings/security?focus=settings-security-card)" in lines
    )
    assert lines.count("TOPIC DETAIL") == 1 and sum(line.startswith("--- ") for line in lines) == 1
    assert lines[lines.index("EARLIER IN THIS CONVERSATION") + 1 :][:2] == [
        "User: Where is 2fa?",
        "Assistant: Under Security.",
    ]
    assert "WHY YOU HAVE NO DATA FUNCTIONS THIS TURN" in lines and "Die Daten sind versiegelt." in lines
    assert lines[-2:] == ["QUESTION (answer in the user's language, locale=de-CH)", "how do I turn on 2fa"]


def test_a_prompt_without_hits_says_so_and_without_links_is_kastlans_index() -> None:
    prompt = build_prompt(corpus(), "zebra", [], "en", index_links=False)
    assert prompt.startswith("HELP TOPICS (id | title)\npage.budget | Budget\n")
    assert "(no topic matched the wording of this question)" in prompt
    assert "EARLIER IN THIS CONVERSATION" not in prompt and "WHY YOU HAVE" not in prompt


def test_the_note_is_empty_without_a_reason_or_its_wording() -> None:
    assert no_data_note(None, "en", NOTES) == ""
    assert no_data_note("quota", "en", NOTES) == ""
    assert no_data_note("sealed", "en", NOTES) == "\nWHY YOU HAVE NO DATA FUNCTIONS THIS TURN\nThe data is sealed."


def test_a_reply_is_read_forgivingly() -> None:
    assert coerce_json_object(' {"answer": "x"} ') == {"answer": "x"}
    assert coerce_json_object('```json\n{"answer": "x"}\n```') == {"answer": "x"}
    assert coerce_json_object("[1, 2]") == [1, 2]
    with pytest.raises(json.JSONDecodeError):
        coerce_json_object("no object here")


def test_a_reply_is_distrusted_field_by_field() -> None:
    known = {"setting.twofactor"}.__contains__
    answer = answer_from_reply(
        {"answer": " Open Security. ", "topic_id": "setting.twofactor", "data_question": 1},
        model="gemini-x",
        tokens=(120, 30),
        known_topic=known,
    )
    assert (answer.text, answer.topic_id, answer.data_question, answer.answered) == (
        "Open Security.",
        "setting.twofactor",
        True,
        True,
    )
    assert (answer.model, answer.input_tokens, answer.output_tokens) == ("gemini-x", 120, 30)
    invented = answer_from_reply(
        {"answer": "x", "topic_id": "page.dreamt", "answered": False}, model="m", tokens=(None, None), known_topic=known
    )
    assert invented.topic_id is None and not invented.answered
    empty = answer_from_reply({}, model="m", tokens=(None, None), known_topic=known)
    assert empty.text == "" and not empty.answered and empty.topic_id is None


def test_the_price_book_prices_a_call_at_its_model_on_its_day() -> None:
    book = PriceBook(
        {
            "flash": (ModelPrice(date.min, 0.825, 4.125), ModelPrice(date(2027, 1, 1), 1.65, 8.25)),
            "lite": (ModelPrice(date(2026, 1, 1), 0.33, 2.75),),
        },
        fallback=(0.5, 1.0),
        today=lambda: date(2026, 12, 2),
    )
    assert book.per_mtok("flash") == (0.825, 4.125)
    assert book.per_mtok("flash", on=date(2027, 1, 1)) == (1.65, 8.25)
    # Before a model's first step: its first price.
    assert book.per_mtok("lite", on=date(2025, 6, 1)) == (0.33, 2.75)
    assert book.per_mtok("unknown") == book.per_mtok(None) == (0.5, 1.0)
    assert book.cost_usd(1_000_000, 200_000, model="flash") == pytest.approx(0.825 + 0.825)
    assert book.cost_usd(None, None, model="flash") == 0.0
    assert book.cost_usd(0, 1_000_000, model="lite", on=date(2026, 6, 1)) == pytest.approx(2.75)


def test_the_fallback_is_read_at_every_call_and_today_is_utc() -> None:
    setting = [0.1, 0.2]
    book = PriceBook({}, fallback=lambda: (setting[0], setting[1]))
    assert book.per_mtok("x") == (0.1, 0.2)
    setting[0] = 0.3
    assert book.per_mtok("x") == (0.3, 0.2)
    assert PriceBook({"m": (ModelPrice(date.min, 1.0, 2.0),)}).per_mtok("m") == (1.0, 2.0)
    assert PriceBook({}).per_mtok("x") == (0.0, 0.0)


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ((), "at least one price"),
        ((ModelPrice(date(2026, 2, 1), 1, 1), ModelPrice(date(2026, 1, 1), 1, 1)), "oldest first"),
        ((ModelPrice(date(2026, 1, 1), 1, 1), ModelPrice(date(2026, 1, 1), 2, 2)), "oldest first"),
        ((ModelPrice(date.min, -1, 1),), "never negative"),
    ],
)
def test_a_malformed_book_is_refused(steps: tuple[ModelPrice, ...], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        PriceBook({"m": steps})


def test_texts_pick_the_readers_language_and_fill_in_values() -> None:
    texts = AssistantTexts(refusals={"guest": {"en": "Not in a budget you are a guest of."}})
    assert texts.say(texts.figure_lives_on, "de-CH", title="Konten") == " Die Zahl steht auf „Konten“."
    assert texts.say(texts.no_match, "fr-CH").startswith("Je ne trouve rien")
    assert texts.say(texts.no_match, None) == "Dazu finde ich nichts in der App-Hilfe."
    assert texts.refusal("guest", "en") == "Not in a budget you are a guest of."
    assert texts.refusal("sealed", "it") == DEFAULT_TEXTS.refusal(None, "it") == "Non posso vedere i Suoi dati."
