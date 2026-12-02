"""The corpus script's helpers: reading catalogues, the document's checks, writing and --check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eifi1_server_kit.assistant import HelpCorpus
from eifi1_server_kit.assistant.corpus_build import (
    PROSE_SUFFIXES,
    corpus_document,
    corpus_main,
    first_prose,
    keyword_list,
    lookup,
    prose_for,
    render_corpus,
    require_yield,
)

TREE: dict[str, Any] = {
    "settings": {
        "swipe_section": "Swipe",
        "swipe_help": "Swipe a row left to delete it, right to mark it done.",
        "kw_theme": "dark, light , system,",
        "group_display_help": "How the app looks on this device.",
        "nested": {"page_explainer": "A long explanation of what this page is for and how to use it well."},
        "count": 3,
    },
    "budget": {
        "lede_hint": "Short hint.",
        "assign_help": "Swipe a row left to delete it, right to mark it done.",
        "spaced_desc": "  Every franc gets a job, until nothing is left to assign to a category.  ",
    },
}


def test_lookup_resolves_a_dotted_key_or_answers_empty() -> None:
    assert lookup(TREE, "settings.swipe_section") == "Swipe"
    assert lookup(TREE, "settings.missing") == ""
    assert lookup(TREE, "settings.swipe_section.deeper") == ""
    assert lookup(TREE, "settings.count") == ""
    assert lookup(TREE, "settings.nested") == ""


def test_keyword_list_splits_on_commas_or_whitespace() -> None:
    assert keyword_list(TREE, "settings.kw_theme") == ["dark", "light", "system"]
    assert keyword_list({"kw": "dark  light"}, "kw", sep=None) == ["dark", "light"]
    assert keyword_list(TREE, "settings.none") == []


def test_first_prose_takes_the_first_candidate_that_resolves() -> None:
    assert first_prose(TREE, ["settings.theme_help", "settings.group_display_help"]) == (
        "How the app looks on this device."
    )
    assert first_prose(TREE, ["settings.nothing"]) == ""


def test_prose_for_collects_long_help_strings_deduplicated_longest_first() -> None:
    prose = prose_for(TREE, ["settings", "budget", "absent"])
    assert prose == [
        "Every franc gets a job, until nothing is left to assign to a category.",
        "A long explanation of what this page is for and how to use it well.",
        "Swipe a row left to delete it, right to mark it done.",
    ]
    assert prose_for(TREE, ["settings", "budget"], limit=1) == prose[:1]
    assert prose_for(TREE, ["budget"], min_chars=5, suffixes=("_hint",)) == ["Short hint."]
    assert "_help" in PROSE_SUFFIXES


def test_require_yield_is_a_floor() -> None:
    assert require_yield([1, 2], 2, "nav-items.ts") == [1, 2]
    with pytest.raises(SystemExit, match=r"nav-items.ts yielded 1 \(<2\)"):
        require_yield([1], 2, "nav-items.ts")


def _topic(topic_id: str, **overrides: Any) -> dict[str, Any]:
    return {
        "id": topic_id,
        "kind": "page",
        "route": "/x",
        "title": {"en": "X", "de": "X"},
        "keywords": {},
        "body": {},
        **overrides,
    }


def test_the_document_is_checked_and_reads_as_a_corpus() -> None:
    document = corpus_document([_topic("page.a"), _topic("page.b")], locales=("en", "de"), built_from=["b", "a"])
    assert document["version"] == 1 and document["built_from"] == ["a", "b"]
    assert HelpCorpus(document).topic("page.a", "de") is not None
    assert "built_from" not in corpus_document([_topic("page.a")], locales=["en"])
    with pytest.raises(SystemExit, match=r"duplicate topic ids: \['page.a'\]"):
        corpus_document([_topic("page.a"), _topic("page.a")], locales=["en"])
    with pytest.raises(SystemExit, match="an id, a kind and a route"):
        corpus_document([_topic("page.a", route="")], locales=["en"])
    with pytest.raises(SystemExit, match=r"page\.a has no title in de"):
        corpus_document([_topic("page.a", title={"en": "X"})], locales=["en", "de"])
    assert corpus_document([_topic("page.a", title={})], locales=["en"], require_titles=False)


def test_render_sorts_keys_unless_told_not_to() -> None:
    document = {"version": 1, "topics": [], "locales": ["en"]}
    assert render_corpus(document).startswith('{\n "locales"')
    assert render_corpus(document, sort_keys=False).startswith('{\n "version"')
    assert render_corpus({"t": "é"}).endswith('"é"\n}\n')


def test_main_writes_then_checks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "data" / "help_corpus.json"

    def build() -> dict[str, Any]:
        return corpus_document([_topic("page.a")], locales=["en"])

    script = "scripts/build_help_corpus.py"
    assert corpus_main(build, out, script=script, argv=["--check"]) == 1
    assert "help_corpus.json is stale — run scripts/build_help_corpus.py" in capsys.readouterr().err
    assert corpus_main(build, out, script=script, argv=[]) == 0
    assert "1 topics" in capsys.readouterr().out
    assert json.loads(out.read_text(encoding="utf-8"))["topics"][0]["id"] == "page.a"
    assert corpus_main(build, out, script=script, argv=["--check"]) == 0
    assert "help_corpus.json is current (1 topics)" in capsys.readouterr().out
    out.write_text("{}", encoding="utf-8")
    assert corpus_main(build, out, script=script, argv=["--check"], sort_keys=False) == 1
