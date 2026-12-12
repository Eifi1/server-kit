"""Private apps stay unnamed (README → "Private apps stay unnamed"; Marcel, 2026-12-12).

This repository and its wheel are public; most of the apps that build on the kit are not.
A document, docstring, comment, test, commit message or changelog line calls such an app
App A, App B or App C, and never points into its files.

The names are held as SHA-256 hashes of their lowercase spelling, so this file does not name
them either. A text is split into words (letters and digits); a word, or two words joined by
``-`` or ``_``, whose hash is on the list is a mention.

    python scripts/private_names.py --baseline          rewrite scripts/private-names-baseline.json
    python scripts/private_names.py --pushed <remote>   pre-push: refuse a pushed commit message with one

tests/test_private_names.py holds the tree against the baseline: a file may not gain a
mention, and README.md and CHANGELOG.md hold none. The code's docstrings and comments lose
theirs when a change touches them; the API reference the ui-kit showcase prints follows them
with the next release.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "private-names-baseline.json"

#: sha256(lowercase name), one per private app and former name.
NAME_HASHES = frozenset(
    {
        "8dfb6c49c2e167f1e539fecc7e8012961f29426f3827526f9622b3a38a0cfa3d",
        "81668b0582657545e068785ef63c04234ad2531f25d4b20a362c3ebfcc6eade1",
        "02cea66a8bb9f90045876f358cabe27d7798c7bb13720707112810f6c37b8c8f",
        "3c0e040f15e7e58464e4d743921d105719226f077dbbd7b5b3c74415122cfac4",
        "33a6d3650f3589cac3bccdf18119e349b17101b1ac1522609fe7874d477d33c6",
        "2de56ff52de5bd92354b742dc0da285bae76480341f0ddcd05dfc2b09cd7f232",
        "1c18af054048fdf9fdafe24ec396cd00324ec2f1c8c942fe968df0d7a3d1c27e",
    }
)

_WORD = re.compile(r"[A-Za-z0-9]+")
_BINARY = re.compile(r"\.(png|jpe?g|gif|webp|ico|woff2?|ttf|otf|pdf|zip|gz|whl)$", re.IGNORECASE)


def _hash(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def find_private_names(text: str, hashes: frozenset[str] = NAME_HASHES) -> list[int]:
    """The 1-based line of each mention of a private app in ``text``.

    ``hashes`` is for the tests, which hold the word splitting to made-up names.
    """
    words = list(_WORD.finditer(text))
    lines: list[int] = []
    i = 0
    while i < len(words):
        word = words[i].group().lower()
        if _hash(word) in hashes:
            lines.append(text.count("\n", 0, words[i].start()) + 1)
            i += 1
            continue
        if i + 1 < len(words):
            nxt = words[i + 1]
            between = text[words[i].end() : nxt.start()]
            if between in ("-", "_") and _hash(f"{word}-{nxt.group().lower()}") in hashes:
                lines.append(text.count("\n", 0, words[i].start()) + 1)
                i += 2
                continue
        i += 1
    return lines


def tracked_text_files(root: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=True).stdout
    return [path for path in out.split("\0") if path and not _BINARY.search(path)]


def count_tree(root: Path = ROOT) -> dict[str, int]:
    """path → number of mentions, for every tracked file that has one."""
    counts: dict[str, int] = {}
    for path in tracked_text_files(root):
        if path == "scripts/private-names-baseline.json":  # file paths only
            continue
        try:
            text = (root / path).read_text(encoding="utf-8")
        except FileNotFoundError, UnicodeDecodeError:
            continue
        n = len(find_private_names(text))
        if n:
            counts[path] = n
    return counts


def _pushed_messages(remote: str, stdin: str) -> list[tuple[str, str]]:
    """(sha, message) of every commit a push sends that the remote does not have yet."""
    tips = []
    for line in stdin.splitlines():
        parts = line.split()
        if len(parts) != 4 or set(parts[1]) == {"0"} or parts[0].startswith("refs/tags/"):
            continue
        tips.append(parts[1])
    if not tips:
        return []
    shas = subprocess.run(
        ["git", "rev-list", *tips, "--not", f"--remotes={remote}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [
        (
            sha,
            subprocess.run(
                ["git", "log", "-1", "--format=%B", sha], cwd=ROOT, capture_output=True, text=True, check=True
            ).stdout,
        )
        for sha in shas
    ]


def main(argv: list[str]) -> int:
    if argv[:1] == ["--baseline"]:
        counts = dict(sorted(count_tree().items()))
        BASELINE.write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
        print(f"private-names: {len(counts)} files, {sum(counts.values())} mentions in the baseline.")
        return 0
    if argv[:1] == ["--pushed"]:
        remote = argv[1] if len(argv) > 1 else "origin"
        bad = [sha[:9] for sha, message in _pushed_messages(remote, sys.stdin.read()) if find_private_names(message)]
        if bad:
            print(
                f"pre-push: a commit message names a private app ({', '.join(bad)}). "
                "Call it App A, App B or App C (README → Private apps stay unnamed).",
                file=sys.stderr,
            )
            return 1
        return 0
    print("usage: private_names.py --baseline | --pushed <remote>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
