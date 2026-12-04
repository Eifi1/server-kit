"""The running version, its changelog and the health check (``eifi1_server_kit.version``,
round A of the kit inventory A9): keksdose's parser and routes, Kurvenschmiede's, Staunlabor's
and kastlan's health answer.

No ``from __future__ import annotations``: the routes are read by FastAPI.
"""

import importlib
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from eifi1_server_kit.version import (
    ChangelogSection,
    ChangelogVersion,
    HealthResponse,
    load_changelog,
    parse_changelog,
    released_at,
)
from eifi1_server_kit.version import changelog as changelog_module
from eifi1_server_kit.version.router import HEALTH_DESCRIPTION, health_router, version_router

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


# --- keksdose's document (0.35) ----------------------------------------------------------------
# keksdose's own routes and models as they are written (`adapters/api/health_router.py`,
# `version_router.py`, `domain/schemas/health.py`, `version.py`): the reference its generated
# client types are checked against.


class Keksdose:
    """Its models under their own names, which are the schemas' names in the document."""

    class HealthResponse(BaseModel):
        status: str
        version: str

    class ChangelogSection(BaseModel):
        title: str
        items: list[str] = []

        model_config = {"json_schema_serialization_defaults_required": True}

    class ChangelogVersion(BaseModel):
        version: str
        date: str | None
        sections: list[Keksdose.ChangelogSection] = []

        model_config = {"json_schema_serialization_defaults_required": True}

    class VersionResponse(BaseModel):
        version: str
        released_at: str | None
        changelog: list[Keksdose.ChangelogVersion]


def _keksdoses_own_app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/health", response_model=Keksdose.HealthResponse, tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.4.1"}

    @app.get("/api/v1/version", response_model=Keksdose.VersionResponse, tags=["version"])
    async def version(include_changelog: bool = True) -> dict[str, Any]:
        """The running version. Pass ``include_changelog=false`` to omit the release
        history, which is most of the response."""
        # A comment after the docstring, as keksdose's: no part of the document.
        return {"version": "0.4.1", "released_at": None, "changelog": []}

    return app


def test_keksdoses_document_is_unchanged_by_taking_the_kits_routes() -> None:
    """The operation ids, summaries and descriptions, ``status`` required, the schemas without a
    description: keksdose's OpenAPI, and so its generated client types, stay as they are."""
    kit = FastAPI()
    kit.include_router(health_router(version="0.4.1", description=None), prefix="/api/v1")
    kit.include_router(version_router(version="0.4.1", changelog=None, name="version"), prefix="/api/v1")
    assert kit.openapi() == _keksdoses_own_app().openapi()


def test_the_kits_defaults_name_the_routes_and_describe_them() -> None:
    """What an app that passes nothing gets: Kurvenschmiede's ``/health`` keeps its description,
    and the version route is ``version_info`` as before."""
    app = FastAPI()
    app.include_router(health_router(version="0.4.1"))
    app.include_router(version_router(version="0.4.1", changelog=None))
    app.include_router(
        version_router(version="0.4.1", changelog=None, path="/about", name="about", description="Ours.")
    )
    paths = app.openapi()["paths"]
    assert paths["/health"]["get"]["operationId"] == "health_health_get"
    assert paths["/health"]["get"]["description"] == HEALTH_DESCRIPTION
    assert paths["/version"]["get"]["operationId"] == "version_info_version_get"
    assert paths["/version"]["get"]["summary"] == "Version Info"
    assert paths["/version"]["get"]["description"].startswith("The running version.")
    assert (paths["/about"]["get"]["summary"], paths["/about"]["get"]["description"]) == ("About", "Ours.")


def test_health_status_is_required_on_the_wire_and_optional_to_build() -> None:
    """0.35: ``status`` is in every answer's required list without a default, as keksdose's
    model had it; built in Python without it, it is still ``ok`` (0.33's callers)."""
    schema = HealthResponse.model_json_schema(mode="serialization")
    assert schema["required"] == ["status", "version"]
    assert schema["properties"]["status"] == {"title": "Status", "type": "string"}
    assert "description" not in schema
    assert HealthResponse(version="0.4.1").status == "ok"


def test_the_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.version.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"version\.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.version.router")
