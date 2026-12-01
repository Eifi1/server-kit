"""The running version, its changelog and the health check (``eifi1_server_kit.version``,
round A of the kit inventory A9): keksdose's parser and routes, Kurvenschmiede's, Staunlabor's
and kastlan's health answer.

No ``from __future__ import annotations``: the routes are read by FastAPI.
"""

import importlib
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from eifi1_server_kit.version import (
    ChangelogSection,
    ChangelogVersion,
    load_changelog,
    parse_changelog,
    released_at,
)
from eifi1_server_kit.version import changelog as changelog_module
from eifi1_server_kit.version.router import health_router, version_router

CHANGELOG = """# Changelog

All notable changes. Lines before the first release are no release's.

## [Unreleased]

### Added

* **app_routes:** not released yet

## [0.4.1](https://github.com/Eifi1/app/compare/v0.4.0...v0.4.1) (2026-11-20)

### Bug Fixes

* **feedback:** a long bullet
  that wraps onto a second line ([abc1234](https://github.com/Eifi1/app/commit/abc1234))
* a second one

  A paragraph after a blank line belongs to no bullet.

## [0.4.0] (2026-11-01)

- a bullet before any section
### Features

- **sync:** paged pulls

## 0.3.0 - 2026-10-01

## [0.2.0-beta.1]
"""


def test_the_releases_come_newest_first_with_their_sections_and_bullets() -> None:
    releases = parse_changelog(CHANGELOG)
    assert [(r.version, r.date) for r in releases] == [
        ("0.4.1", "2026-11-20"),
        ("0.4.0", "2026-11-01"),
        ("0.3.0", "2026-10-01"),
        ("0.2.0-beta.1", None),
    ]
    assert releases[0].sections == [
        ChangelogSection(
            title="Bug Fixes",
            items=[
                "**feedback:** a long bullet that wraps onto a second line "
                "([abc1234](https://github.com/Eifi1/app/commit/abc1234))",
                "a second one",
            ],
        )
    ]
    assert releases[1].sections == [
        ChangelogSection(title="Notes", items=["a bullet before any section"]),
        ChangelogSection(title="Features", items=["**sync:** paged pulls"]),
    ]
    assert releases[2].sections == []


def test_unreleased_entries_belong_to_no_release() -> None:
    assert all(
        "not released yet" not in item for r in parse_changelog(CHANGELOG) for s in r.sections for item in s.items
    )
    assert parse_changelog("## [Unreleased]\n\n* nothing yet\n") == []


def test_the_shape_is_the_one_the_ui_kit_reads() -> None:
    release = ChangelogVersion(version="1.0.0", date=None)
    assert release.model_dump() == {"version": "1.0.0", "date": None, "sections": []}
    schema = ChangelogVersion.model_json_schema(mode="serialization")
    assert sorted(schema["required"]) == ["date", "sections", "version"]


def test_a_missing_file_is_no_release(tmp_path: Path) -> None:
    assert load_changelog(tmp_path / "CHANGELOG.md") == []
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    assert len(load_changelog(tmp_path / "CHANGELOG.md")) == 4


def test_the_running_version_s_day_else_the_newest_release_s() -> None:
    releases = parse_changelog(CHANGELOG)
    assert released_at("0.4.0", releases) == "2026-11-01"
    assert released_at("0.4.2-dev", releases) == "2026-11-20"
    assert released_at("0.4.0", []) is None


# --- the routes ------------------------------------------------------------------------------


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_health_answers_the_version_with_nothing_behind_it() -> None:
    app = FastAPI()
    app.include_router(health_router(version="0.4.1"), prefix="/api/v1")
    app.include_router(health_router(version="0.4.1", path="/healthz", tags=()))
    async with _client(app) as client:
        assert (await client.get("/api/v1/health")).json() == {"status": "ok", "version": "0.4.1"}
        assert (await client.get("/healthz")).json() == {"status": "ok", "version": "0.4.1"}


async def test_version_answers_the_changelog_unless_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG, encoding="utf-8")
    reads: list[Path | str] = []
    load = changelog_module.load_changelog

    def counting(where: Path | str) -> list[ChangelogVersion]:
        reads.append(where)
        return load(where)

    monkeypatch.setattr("eifi1_server_kit.version.router.load_changelog", counting)
    app = FastAPI()
    app.include_router(version_router(version="0.4.1", changelog=path), prefix="/api/v1")
    async with _client(app) as client:
        full = (await client.get("/api/v1/version")).json()
        short = (await client.get("/api/v1/version", params={"include_changelog": "false"})).json()
    assert full["version"] == "0.4.1" and full["released_at"] == "2026-11-20"
    assert [release["version"] for release in full["changelog"]] == ["0.4.1", "0.4.0", "0.3.0", "0.2.0-beta.1"]
    assert short == {"version": "0.4.1", "released_at": "2026-11-20", "changelog": []}
    assert reads == [path]  # read once, at the first request that asked


async def test_version_without_a_changelog_answers_the_version() -> None:
    app = FastAPI()
    app.include_router(version_router(version="0.4.1", changelog=None))
    async with _client(app) as client:
        assert (await client.get("/version")).json() == {"version": "0.4.1", "released_at": None, "changelog": []}


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.version.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"version\.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.version.router")
