"""Private apps stay unnamed (scripts/private_names.py; Marcel, 2026-12-12).

The repository and its wheel are public; App A, App B and App C are not. README.md and
CHANGELOG.md name none of them; the code's docstrings and comments still do in places and
lose those mentions as changes touch them: a file may hold at most its baseline's count, and
the baseline follows every drop (``uv run python scripts/private_names.py --baseline``).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("private_names", ROOT / "scripts" / "private_names.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


names = _module()
TREE: dict[str, int] = names.count_tree()
BASELINE: dict[str, int] = json.loads((ROOT / "scripts" / "private-names-baseline.json").read_text(encoding="utf-8"))

#: What a reader of the repository reads first: none left, and none may come back.
CLEAN = ("README.md", "CHANGELOG.md")


def test_no_file_gains_a_mention() -> None:
    grown = [f"{path}: {n} (baseline {BASELINE.get(path, 0)})" for path, n in TREE.items() if n > BASELINE.get(path, 0)]
    assert grown == [], "call the app App A, App B or App C, and point into none of its files"


def test_the_baseline_follows_every_drop() -> None:
    stale = [f"{path}: baseline {n}, now {TREE.get(path, 0)}" for path, n in BASELINE.items() if TREE.get(path, 0) < n]
    assert stale == [], "run uv run python scripts/private_names.py --baseline"


def test_the_readme_and_the_changelog_hold_none() -> None:
    assert [path for path in CLEAN if path in TREE] == []


# --- the word splitting, held to made-up names: the real ones are only hashes ----------------


def _sha(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


HASHES = frozenset({_sha("zebrafish"), _sha("blue-whale")})


def _count(text: str) -> int:
    return len(names.find_private_names(text, HASHES))


def test_a_name_in_any_case_with_a_possessive_in_a_path_or_an_identifier() -> None:
    assert _count("the zebrafish app") == 1
    assert _count("Zebrafish's page, ZEBRAFISH_TOKEN, backend/zebrafish/x.py") == 3


def test_a_two_word_name_joined_by_a_hyphen_or_an_underscore_and_not_as_loose_words() -> None:
    assert _count("blue-whale and blue_whale") == 2
    assert _count("a blue whale") == 0


def test_a_word_that_only_contains_a_name_is_none() -> None:
    assert _count("zebrafishes, minizebrafish") == 0


def test_each_mention_has_its_line() -> None:
    assert names.find_private_names("one\ntwo zebrafish\nthree", HASHES) == [2]


def test_one_hash_per_private_app_and_former_name() -> None:
    assert len(names.NAME_HASHES) == 7
