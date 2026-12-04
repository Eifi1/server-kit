"""The running version and its changelog as the wire shapes the apps' ``/version`` answers.

keksdose ``domain/services/changelog_service.py`` and ``domain/schemas/version.py`` (round A of
the kit inventory A9): the CHANGELOG.md the release tool writes, parsed into releases and their
sections, so the app's changelog page and what's-new dialog (the ui-kit's ``ReleaseNotes``,
which takes this shape as it comes) need no parser of their own.

**keksdose's document, unchanged** (0.35): the wire shapes write into an app's OpenAPI exactly
what keksdose's own models wrote — no description on the schemas (the docstrings here are the
code's, kept out of the document), every field required in an answer, ``HealthResponse.status``
without a default — so an app that takes the routes regenerates no client type.

Layer 1: Pydantic and the standard library.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "ChangelogSection",
    "ChangelogVersion",
    "HealthResponse",
    "VersionResponse",
    "load_changelog",
    "parse_changelog",
    "released_at",
]

#: A release's heading in every shape the apps' release tools write: ``## [0.32.0] (2026-11-15)``,
#: ``## [0.32.0](https://…/compare/…) (2026-11-15)``, ``## 0.4.1 - 2026-01-01``. ``Unreleased``
#: is no release: its lines are read with nobody's.
_VERSION_HEADING = re.compile(
    r"^##\s+\[?(?P<version>\d+\.\d+\.\d+[^\s\]]*)\]?(?:\([^)]*\))?\s*[-(]?\s*(?P<date>[^)\s]+)?"
)
_SECTION_HEADING = re.compile(r"^###\s+(?P<title>.+)$")
_ITEM = re.compile(r"^[*-]\s+(?P<body>.+)$")
#: The section a release's bullets go in when no ``###`` heading came before them.
_NOTES = "Notes"


def _without_description(schema: dict[str, Any]) -> None:
    """A wire shape's schema as keksdose's model wrote it: the class's docstring is the code's,
    not a description in the app's document (and in its generated client types)."""
    schema.pop("description", None)


def _without_default(schema: dict[str, Any]) -> None:
    """A field's schema without its default: required and bare in the document, while a
    caller building the model in Python may still leave it out."""
    schema.pop("default", None)


#: The wire shapes' configuration: every field required in an answer (a default is always
#: sent), no description.
_WIRE = ConfigDict(json_schema_serialization_defaults_required=True, json_schema_extra=_without_description)


class ChangelogSection(BaseModel):
    """One ``###`` section of a release: its heading as written and its bullets, raw."""

    model_config = _WIRE

    #: The heading as written: "Added", "Bug Fixes", "⚠ BREAKING CHANGES"; "Notes" for bullets
    #: under no heading.
    title: str
    #: Each bullet's text, its continuation lines joined to it by a space.
    items: list[str] = []


class ChangelogVersion(BaseModel):
    """One release of the changelog."""

    model_config = _WIRE

    #: ``"0.32.0"``, without brackets.
    version: str
    #: The release day as the heading writes it (``2026-11-15``), or ``None``.
    date: str | None
    sections: list[ChangelogSection] = []


class VersionResponse(BaseModel):
    """``GET /version``'s answer (keksdose's)."""

    model_config = _WIRE

    #: The running version.
    version: str
    #: The running version's day in the changelog, else the newest release's; ``None`` without one.
    released_at: str | None
    #: Every release, newest first; empty with ``include_changelog=false``.
    changelog: list[ChangelogVersion]


class HealthResponse(BaseModel):
    """``GET /health``'s answer: the process answers, and which version it runs."""

    model_config = _WIRE

    #: Always ``"ok"``: a process that answers is up. Required in the document (0.35, keksdose's
    #: ``status: str``), so a client's type has it; ``HealthResponse(version=…)`` still builds.
    status: str = Field(default="ok", json_schema_extra=_without_default)
    #: The running version.
    version: str


def parse_changelog(text: str) -> list[ChangelogVersion]:
    """The releases of a CHANGELOG.md, in the file's order (newest first, as release tools write
    it) — keksdose's parser::

        releases = parse_changelog(Path("CHANGELOG.md").read_text(encoding="utf-8"))

    A ``##`` heading with a version opens a release, a ``###`` heading a section in it, a ``-``
    or ``*`` bullet an item; an indented line continues the item before it (a long bullet
    wrapped, which keksdose's copy dropped). Bullets before the first ``###`` of a release go in
    a section called "Notes". Lines before the first release (the title, the ``Unreleased``
    entries) and anything that is neither are skipped.
    """
    versions: list[ChangelogVersion] = []
    release: ChangelogVersion | None = None
    section: ChangelogSection | None = None
    open_item = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            open_item = False
            continue
        if heading := _VERSION_HEADING.match(line):
            release = ChangelogVersion(version=heading["version"], date=(heading["date"] or "").strip("([]) ") or None)
            versions.append(release)
            section, open_item = None, False
            continue
        if line.startswith("## "):
            release, section, open_item = None, None, False  # Unreleased, or another ## heading
            continue
        if release is None:
            continue
        if titled := _SECTION_HEADING.match(line):
            section = ChangelogSection(title=titled["title"].strip())
            release.sections.append(section)
            open_item = False
            continue
        if item := _ITEM.match(line):
            if section is None:
                section = ChangelogSection(title=_NOTES)
                release.sections.append(section)
            section.items.append(item["body"].strip())
            open_item = True
            continue
        if open_item and section is not None and raw[:1].isspace():
            section.items[-1] = f"{section.items[-1]} {line.strip()}"
    return versions


def load_changelog(path: Path | str) -> list[ChangelogVersion]:
    """:func:`parse_changelog` of the file at ``path``; ``[]`` when there is none (a build that
    did not copy it), so ``/version`` still answers the version."""
    file = Path(path)
    if not file.is_file():
        return []
    return parse_changelog(file.read_text(encoding="utf-8"))


def released_at(version: str, changelog: list[ChangelogVersion]) -> str | None:
    """The day ``version`` was released by the changelog; for a version it does not name (a
    build between releases), the newest release's day; ``None`` for an empty changelog."""
    release = next((entry for entry in changelog if entry.version == version), changelog[0] if changelog else None)
    return release.date if release is not None else None
