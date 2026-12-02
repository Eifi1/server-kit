"""Helpers for the app's corpus script: reading its catalogues, writing and checking the JSON.

keksdose ``scripts/build_help_corpus.py`` and kastlan's port of it each generate the corpus
from the frontend's own registries — the nav, the settings catalogue, the tours, the help
strings — because a hand-written document beside them is the list that goes stale silently.
The extractors (a regex over the app's TypeScript, which settings shape, which namespaces hold
which page's prose) are the app's: the registries differ. What both wrote twice is here::

    from eifi1_server_kit.assistant.corpus_build import corpus_document, corpus_main, lookup

    def build() -> dict[str, Any]:
        trees = {"en": load("en.json"), "de": load("de-CH.json")}
        topics = [...]  # the app's extractors, with lookup / keyword_list / first_prose / prose_for
        return corpus_document(topics, locales=("en", "de"), built_from=[...])

    if __name__ == "__main__":
        raise SystemExit(corpus_main(build, OUT_PATH, script="scripts/build_help_corpus.py"))

``python scripts/build_help_corpus.py`` writes it; ``--check`` fails when the checked-in file
is not what the sources make, and the app's test runs that check, so the corpus cannot drift
from the UI. Checked in rather than built at boot: the backend image carries no frontend.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence, Sized
from pathlib import Path
from typing import Any

from eifi1_server_kit.assistant.corpus import CORPUS_VERSION

__all__ = [
    "PROSE_SUFFIXES",
    "corpus_document",
    "corpus_main",
    "first_prose",
    "keyword_list",
    "lookup",
    "prose_for",
    "render_corpus",
    "require_yield",
]

#: i18n key suffixes that hold PROSE rather than a label (keksdose): the app's own account of
#: itself, which is what the model answers from.
PROSE_SUFFIXES: tuple[str, ...] = ("_help", "_hint", "_desc", "_explainer", "_note", "help", "hint", "desc")


def lookup(tree: Mapping[str, Any], key: str) -> str:
    """A dotted i18n key's string, or ``""`` when it does not exist (or is not a string).

    Missing rather than raising: a key can be absent from one catalogue while another has it,
    and half a topic is worth more than no corpus."""
    node: Any = tree
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return ""
        node = node[part]
    return node if isinstance(node, str) else ""


def keyword_list(tree: Mapping[str, Any], key: str, *, sep: str | None = ",") -> list[str]:
    """A keyword string as a list, ``[]`` when absent: comma-separated (keksdose's ``kw_*``
    strings) or, with ``sep=None``, split on whitespace (kastlan's)."""
    return [word.strip() for word in lookup(tree, key).split(sep) if word.strip()]


def first_prose(tree: Mapping[str, Any], candidates: Iterable[str]) -> str:
    """The first of several candidate keys that resolves: a setting's own help, then its
    card's, then its group's — a cascade, because a body is all the assistant gets."""
    for key in candidates:
        if text := lookup(tree, key):
            return text
    return ""


def prose_for(
    tree: Mapping[str, Any],
    namespaces: Iterable[str],
    *,
    suffixes: tuple[str, ...] = PROSE_SUFFIXES,
    min_chars: int = 40,
    limit: int = 24,
) -> list[str]:
    """Every prose-shaped string in those namespaces — a key ending in one of ``suffixes``,
    longer than ``min_chars`` — deduplicated, longest first (the cap drops the two-word hints),
    at most ``limit``."""
    found: list[str] = []

    def walk(node: Any, key: str) -> None:
        if isinstance(node, Mapping):
            for child_key, child in node.items():
                walk(child, str(child_key))
        elif isinstance(node, str) and key.endswith(suffixes) and len(node) > min_chars:
            found.append(node.strip())

    for namespace in namespaces:
        walk(tree.get(namespace, {}), namespace)
    return list(dict.fromkeys(sorted(found, key=len, reverse=True)))[:limit]


def require_yield[T: Sized](items: T, minimum: int, what: str) -> T:
    """``items``, or a :class:`SystemExit` when an extractor found fewer than ``minimum`` —
    the guard that makes a regex over TypeScript acceptable: a refactor that changes the shape
    fails the build loudly instead of writing an empty corpus. A floor, not a count."""
    if len(items) < minimum:
        raise SystemExit(f"{what} yielded {len(items)} (<{minimum}) — did its shape change?")
    return items


def corpus_document(
    topics: Sequence[Mapping[str, Any]],
    *,
    locales: Sequence[str],
    built_from: Sequence[str] | None = None,
    require_titles: bool = True,
) -> dict[str, Any]:
    """The corpus document: ``{"version", "locales", "topics"}`` (and ``built_from``, the
    sources, when given). Refuses, as :class:`SystemExit`, a duplicate topic id, a topic
    without ``id``/``kind``/``route``, and with ``require_titles`` one without a title in every
    locale (kastlan's checks)."""
    ids = [str(topic.get("id") or "") for topic in topics]
    duplicates = sorted({topic_id for topic_id in ids if ids.count(topic_id) > 1})
    if duplicates:
        raise SystemExit(f"duplicate topic ids: {duplicates}")
    for topic in topics:
        if not all(topic.get(name) for name in ("id", "kind", "route")):
            raise SystemExit(f"a topic needs an id, a kind and a route: {dict(topic)}")
        if require_titles:
            titles: Mapping[str, str] = topic.get("title") or {}
            missing = [locale for locale in locales if not titles.get(locale)]
            if missing:
                raise SystemExit(f"{topic['id']} has no title in {', '.join(missing)}")
    document: dict[str, Any] = {"version": CORPUS_VERSION, "locales": list(locales), "topics": list(topics)}
    if built_from is not None:
        document["built_from"] = sorted(built_from)
    return document


def render_corpus(document: Mapping[str, Any], *, sort_keys: bool = True) -> str:
    """The checked-in text: UTF-8 as written, one-space indents, a final newline; keys sorted
    (keksdose) unless ``sort_keys=False`` (kastlan's files)."""
    return json.dumps(document, ensure_ascii=False, indent=1, sort_keys=sort_keys) + "\n"


def corpus_main(
    build: Callable[[], Mapping[str, Any]],
    out: Path,
    *,
    script: str,
    argv: Sequence[str] | None = None,
    sort_keys: bool = True,
) -> int:
    """The script's ``main``: write ``out``, or with ``--check`` answer 1 when it is stale.

    ``script`` is how the stale message tells the reader to rebuild it."""
    parser = argparse.ArgumentParser(description="Build the help assistant's corpus.")
    parser.add_argument("--check", action="store_true", help="fail if the corpus is stale")
    args = parser.parse_args(argv)
    document = build()
    text = render_corpus(document, sort_keys=sort_keys)
    count = len(document["topics"])
    if args.check:
        current = out.read_text(encoding="utf-8") if out.exists() else ""
        if current != text:
            print(f"{out.name} is stale — run {script}", file=sys.stderr)
            return 1
        print(f"{out.name} is current ({count} topics)")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} — {count} topics")
    return 0
