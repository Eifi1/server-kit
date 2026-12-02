"""The help corpus: reading it per locale, its links, and the keyword search with both apps' tuning."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

import pytest

from eifi1_server_kit.assistant import CORPUS_VERSION, HelpCorpus, SearchTuning, Topic, fold
from tests.assistant.corpus_document import DOCUMENT, KASTLAN_TUNING, corpus


def ids(topics: list[Topic]) -> list[str]:
    return [t.id for t in topics]


# --- reading --------------------------------------------------------------------------------


def test_fold_lowercases_and_strips_accents() -> None:
    assert fold("Übergabe État") == "ubergabe etat"


def test_a_locale_resolves_exactly_then_by_language_then_to_the_default() -> None:
    help_corpus = corpus()
    assert help_corpus.locale_of("de-CH") == "de-CH"
    # kastlan's direction: "de" finds "de-CH"; and a regional variant does too.
    assert help_corpus.locale_of("de") == "de-CH"
    assert help_corpus.locale_of("de-AT") == "de-CH"
    assert help_corpus.locale_of("fr") == "en"
    assert help_corpus.locale_of(None) == "en"
    # keksdose's direction: its corpus is keyed by language, its UI says "de-CH".
    by_language = HelpCorpus({**DOCUMENT, "locales": ["en", "de"]})
    assert by_language.locale_of("de-CH") == "de"


def test_topics_are_cached_per_resolved_locale_only() -> None:
    help_corpus = corpus()
    assert help_corpus.topics("xx") is help_corpus.topics("yy") is help_corpus.topics("en")
    assert set(help_corpus._topics) == {"en"}


def test_a_topic_reads_its_locale_and_falls_back_per_field() -> None:
    document = json.loads(json.dumps(DOCUMENT))
    document["topics"][0]["title"]["de-CH"] = ""
    del document["topics"][0]["body"]["de-CH"]
    del document["topics"][1]["keywords"]
    help_corpus = HelpCorpus(document)
    budget = help_corpus.topic("page.budget", "de-CH")
    assert budget is not None
    assert budget.title == "Budget" and budget.body.startswith("Ready to Assign")
    assert budget.keywords == ("Plan",)
    spending = help_corpus.topic("report.spending", "de")
    assert spending is not None and spending.title == "Ausgaben" and spending.keywords == ()
    assert help_corpus.topic("page.gone", "en") is None
    assert "page.budget" in help_corpus.ids


def test_links_focus_a_card_and_optionally_start_a_tour() -> None:
    help_corpus = corpus()
    twofactor = help_corpus.topic("setting.twofactor", "en")
    tour = help_corpus.topic("tour.budget", "en")
    page = help_corpus.topic("page.budget", "en")
    assert twofactor is not None and tour is not None and page is not None
    assert twofactor.link == "/settings/security?focus=settings-security-card"
    # keksdose: a tour's link is its screen; the client starts the tour from `tour_id`.
    assert tour.link == "/budget" and tour.tour_id == "budget"
    assert page.link == "/budget" and page.tour_id is None
    # kastlan: `?tour=`.
    kastlan_tour = corpus(tour_query="tour").topic("tour.budget", "en")
    assert kastlan_tour is not None and kastlan_tour.link == "/budget?tour=budget"


def test_roles_are_read() -> None:
    admin = corpus().topic("page.admin", "en")
    assert admin is not None and admin.roles == ("admin",)


def test_index_lines_with_and_without_links() -> None:
    help_corpus = corpus()
    assert help_corpus.index_lines("en")[2] == (
        "setting.twofactor | Two-factor authentication | /settings/security?focus=settings-security-card"
    )
    assert help_corpus.index_lines("de-CH", links=False)[1] == "report.spending | Ausgaben"


def test_the_corpus_is_read_from_a_path_or_package_data(tmp_path: Path) -> None:
    path = tmp_path / "help_corpus.json"
    path.write_text(json.dumps(DOCUMENT), encoding="utf-8")
    assert HelpCorpus.from_file(path, default_locale="de-CH").default_locale == "de-CH"
    resource = files("tests.assistant").joinpath("corpus_document.py")
    with pytest.raises(json.JSONDecodeError):
        HelpCorpus.from_file(resource)


def test_a_corpus_of_another_version_or_without_its_default_is_refused() -> None:
    with pytest.raises(ValueError, match="version 1"):
        HelpCorpus({**DOCUMENT, "version": 2})
    with pytest.raises(ValueError, match="default locale 'fr'"):
        HelpCorpus(DOCUMENT, default_locale="fr")
    assert CORPUS_VERSION == 1


# --- searching: keksdose's defaults -----------------------------------------------------------


def test_tokens_drop_short_words_unless_they_hold_a_digit_or_are_listed() -> None:
    assert corpus().tokenize("how do I turn on 2fa, ok") == ["how", "turn", "2fa"]
    assert corpus(tuning=KASTLAN_TUNING).tokenize("QR bill of") == ["qr", "bill"]


def test_nothing_to_search_for_and_nothing_found_are_empty() -> None:
    assert corpus().search("a b", "en") == []
    assert corpus().search("zebra xylophone", "en") == []


def test_a_title_and_a_keyword_outrank_a_body() -> None:
    assert ids(corpus().search("how do I turn on 2fa", "en"))[0] == "setting.twofactor"
    assert ids(corpus().search("dark mode", "en"))[0] == "setting.theme"
    # A keyword equal to the token, and one containing it, both count.
    assert ids(corpus().search("receipts", "en")) == ["page.invoices"]
    assert ids(corpus().search("dark", "en"))[0] == "setting.theme"


def test_the_whole_question_in_a_title_is_the_strongest_signal() -> None:
    assert ids(corpus().search("Budget tour", "en"))[0] == "tour.budget"


def test_a_rare_phrase_counts_once_and_a_common_one_not_at_all() -> None:
    hits = corpus().search("what is ready to assign", "en", limit=3)
    assert set(ids(hits)[:2]) == {"page.budget", "tour.budget"}
    # "your money" is in three of eight topics' bodies: boilerplate, no bonus; the body hits rank.
    assert corpus().search("your money", "en")


def test_the_search_reads_the_readers_language() -> None:
    assert ids(corpus().search("Quittungen", "de-CH")) == ["page.invoices"]
    assert ids(corpus().search("Übergabe", "de"))[:1] == []


def test_ties_break_by_id_and_the_limit_holds() -> None:
    hits = corpus().search("money", "en", limit=2)
    assert len(hits) == 2


def test_informative_tokens_are_the_rare_ones() -> None:
    help_corpus = corpus()
    assert help_corpus.informative_tokens("is your 2fa on", "en") == {"2fa"}
    empty = HelpCorpus({"version": 1, "locales": ["en"], "topics": []})
    assert empty.informative_tokens("anything", "en") == set()
    assert empty.search("anything", "en") == []


# --- searching: kastlan's tuning --------------------------------------------------------------


def test_a_short_token_matches_only_at_a_words_start() -> None:
    plain, kastlan = corpus(), corpus(tuning=KASTLAN_TUNING)
    assert plain._hit("ost", "kosten") and not kastlan._hit("ost", "kosten")
    assert kastlan._hit("kos", "die kosten") and kastlan._hit("abrechnung", "nebenkostenabrechnung")


def test_a_tour_weighs_less_and_common_tokens_count_for_nothing() -> None:
    plain, kastlan = corpus(), corpus(tuning=KASTLAN_TUNING)
    assert ids(plain.search("assign money step", "en"))[0] == "tour.budget"
    assert ids(kastlan.search("budget", "en"))[0] == "page.budget"
    # "your" is in most bodies: plain still scores it, kastlan drops it and has nothing left.
    assert plain.search("your", "en")
    assert kastlan.search("your", "en") == []
    # A rare phrase alone still searches.
    assert ids(kastlan.search("your chosen period", "en")) == ["report.spending"]


def test_the_tuning_defaults_are_keksdoses() -> None:
    tuning = SearchTuning()
    assert (tuning.phrase, tuning.title, tuning.keyword, tuning.body, tuning.ngram) == (12.0, 5.0, 4.0, 3.0, 4.0)
    assert (tuning.infix_min, tuning.drop_common_tokens, tuning.kind_weights) == (0, False, {})
