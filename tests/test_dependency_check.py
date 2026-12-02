"""The check before a push (``eifi1_server_kit.dependency_check``, 0.33): an open Dependabot alert
blocks unless this checkout's lockfile already fixes it; newer minor/patch versions of the direct
dependencies are a report; each app's differences are its ``pyproject.toml``'s table. The shapes
of gh's, npm's and uv's answers are as they print them (gh 2.4, npm 11.20, uv 0.12.22), trimmed."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from eifi1_server_kit import dependency_check as kit_check


@pytest.fixture(autouse=True)
def _outside_a_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite may itself run from a pre-push hook, which exports GIT_DIR; each test sets
    the git place variables it means."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


ROOT = Path(__file__).resolve().parents[1]

#: gh's alert, as the API answers it (the advisory's description dropped).
ALERT: dict[str, Any] = {
    "number": 7,
    "state": "open",
    "dependency": {
        "package": {"ecosystem": "npm", "name": "minimatch"},
        "manifest_path": "package-lock.json",
        "scope": "development",
        "relationship": "transitive",
    },
    "security_advisory": {"severity": "high", "summary": "minimatch ReDoS"},
    "security_vulnerability": {"first_patched_version": {"identifier": "9.0.7"}},
    "html_url": "https://github.com/example/app/security/dependabot/7",
}


def _alert(ecosystem: str, name: str, manifest: str, patched: str | None, number: int = 7) -> dict[str, Any]:
    vulnerability = {"first_patched_version": {"identifier": patched}} if patched else {"first_patched_version": None}
    return {
        **ALERT,
        "number": number,
        "dependency": {"package": {"ecosystem": ecosystem, "name": name}, "manifest_path": manifest},
        "security_vulnerability": vulnerability,
    }


def _npm_lock(path: Path, packages: Mapping[str, Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"name": "app", "lockfileVersion": 3, "packages": {"": {}, **packages}}))


def _uv_lock(path: Path, packages: Sequence[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f'\n[[package]]\nname = "{name}"\nversion = "{version}"\n' for name, version in packages)
    path.write_text(f"version = 1\nrevision = 3\n{body}")


class Tools:
    """The runner: each tool's answer by its argv's first two words, every call recorded."""

    def __init__(self, answers: Mapping[str, tuple[int, str, str]]) -> None:
        self.answers = dict(answers)
        self.calls: list[tuple[list[str], Path]] = []

    def __call__(self, argv: Sequence[str], cwd: Path) -> tuple[int, str, str]:
        self.calls.append((list(argv), cwd))
        return self.answers.get(" ".join(argv[:2]), (127, "", f"{argv[0]} is not installed"))


def _out() -> tuple[list[str], Any]:
    lines: list[str] = []
    return lines, lines.append


# --- versions, names and holds --------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("1.2.0", (1, 2)),
        ("1.2", (1, 2)),
        ("v2.0.1", (2, 0, 1)),
        ("1.2.3-beta.1", (1, 2, 3)),
        ("2.0.0rc1", (2,)),
        ("0.137", (0, 137)),
        (" 4.17.21 ", (4, 17, 21)),
        ("0.0", ()),
        ("latest", ()),
    ],
)
def test_a_version_is_its_release_numbers(text: str, key: tuple[int, ...]) -> None:
    assert kit_check.version_key(text) == key


def test_a_python_name_is_compared_as_pep_503_does() -> None:
    assert kit_check.normalize("PyJWT") == "pyjwt"
    assert kit_check.normalize("Foo_Bar..baz-_qux") == "foo-bar-baz-qux"


def test_a_hold_holds_from_its_version_on_while_the_app_is_below_it() -> None:
    holds = {"fastapi": "0.137", "@eifi1/ui-kit": kit_check.NEVER}
    assert kit_check.held(holds, "fastapi", "0.136.1", "0.137.0")
    assert kit_check.held(holds, "fastapi", "0.136.1", "0.140.2")
    assert not kit_check.held(holds, "fastapi", "0.136.1", "0.136.3"), "below the hold: proposed"
    assert not kit_check.held(holds, "fastapi", "0.137.0", "0.140.2"), "the app moved past its hold"
    assert kit_check.held(holds, "@eifi1/ui-kit", "0.61.0", "0.61.1"), "never proposed"
    assert not kit_check.held(holds, "vite", "7.0.0", "7.1.0")


# --- the configuration ----------------------------------------------------------------------


def test_no_table_is_the_defaults() -> None:
    config = kit_check.load_config({"project": {"name": "app"}})
    assert config == kit_check.DependencyCheckConfig()
    assert config.repo == "{owner}/{repo}" and config.npm is None and config.holds == {}


def test_the_table_is_read_whole() -> None:
    pyproject = {
        "tool": {
            "eifi1-server-kit": {
                "dependency-check": {
                    "repo": "Eifi1/kastlan",
                    "npm": [".", "frontend"],
                    "holds": {"@eifi1/ui-kit": "*", "fastapi": "0.137"},
                }
            }
        }
    }
    assert kit_check.load_config(pyproject) == kit_check.DependencyCheckConfig(
        repo="Eifi1/kastlan", npm=(".", "frontend"), holds={"@eifi1/ui-kit": "*", "fastapi": "0.137"}
    )


@pytest.mark.parametrize(
    ("table", "said"),
    [
        ("holds", "is not a table"),
        ({"hold": {"fastapi": "0.137"}}, "has no key hold: repo, npm and holds"),
        ({"repo": "kastlan"}, "repo is owner/name"),
        ({"repo": "Eifi1/kastlan\n"}, "repo is owner/name"),
        ({"repo": 7}, "repo is owner/name"),
        ({"npm": "."}, "npm is a list of directories"),
        ({"npm": ["/abs/frontend"]}, "npm is a list of directories"),
        ({"npm": [""]}, "npm is a list of directories"),
        ({"holds": ["fastapi"]}, "maps a name to"),
        ({"holds": {"fastapi": "<0.137"}}, "maps a name to"),
        ({"holds": {"fastapi": "0.137\n"}}, "maps a name to"),
        ({"holds": {"fastapi": 0.137}}, "maps a name to"),
    ],
)
def test_a_table_of_another_shape_is_refused(table: object, said: str) -> None:
    with pytest.raises(kit_check.ConfigError, match=said):
        kit_check.load_config({"tool": {"eifi1-server-kit": {"dependency-check": table}}})


def test_a_tool_section_of_another_shape_is_refused() -> None:
    with pytest.raises(kit_check.ConfigError, match="is not a table"):
        kit_check.load_config({"tool": ["eifi1-server-kit"]})


def test_the_pyproject_is_read_from_the_project(tmp_path: Path) -> None:
    with pytest.raises(kit_check.ConfigError, match=r"no pyproject\.toml to read"):
        kit_check.read_pyproject(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[project\n")
    with pytest.raises(kit_check.ConfigError, match="is not TOML"):
        kit_check.read_pyproject(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\n')
    assert kit_check.read_pyproject(tmp_path) == {"project": {"name": "app"}}


def test_the_kits_own_pyproject_is_the_defaults() -> None:
    """This repository's hook runs the module with no table: gh's repository, no npm project."""
    assert kit_check.load_config(kit_check.read_pyproject(ROOT)) == kit_check.DependencyCheckConfig()
    assert "python -I -m eifi1_server_kit.dependency_check" in (ROOT / ".githooks" / "pre-push").read_text()


# --- the lockfiles --------------------------------------------------------------------------


def test_every_npm_copy_is_read_and_a_link_is_none(tmp_path: Path) -> None:
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "9.0.7"},
            "node_modules/glob/node_modules/minimatch": {"version": "3.1.2"},
            "frontend/node_modules/minimatch": {"version": "9.0.9"},
            "node_modules/not-minimatch": {"version": "0.1.0"},
            "node_modules/@app/minimatch": {"version": "1.0.0"},
            "node_modules/minimatch-linked": {"link": True},
        },
    )
    assert kit_check.lock_versions(tmp_path, "package-lock.json", "npm", "minimatch") == ["9.0.7", "3.1.2", "9.0.9"]


def test_a_pip_package_is_found_by_its_normalised_name(tmp_path: Path) -> None:
    _uv_lock(tmp_path / "backend" / "uv.lock", [("pyjwt", "2.10.1"), ("starlette", "0.47.2")])
    assert kit_check.lock_versions(tmp_path, "backend/uv.lock", "pip", "PyJWT") == ["2.10.1"]
    assert kit_check.lock_versions(tmp_path, "backend/uv.lock", "pip", "urllib3") == []


def test_the_lockfile_nearest_the_manifest_is_read(tmp_path: Path) -> None:
    """A workspace's own package.json (a direct dependency of the frontend) resolves in the
    root's lockfile; a pyproject.toml in the uv.lock beside it."""
    _npm_lock(tmp_path / "package-lock.json", {"node_modules/vite": {"version": "7.1.5"}})
    _uv_lock(tmp_path / "backend" / "uv.lock", [("fastapi", "0.136.1")])
    assert kit_check.lock_versions(tmp_path, "frontend/package.json", "npm", "vite") == ["7.1.5"]
    assert kit_check.lock_versions(tmp_path, "backend/pyproject.toml", "pip", "fastapi") == ["0.136.1"]


@pytest.mark.parametrize(
    ("manifest", "ecosystem"),
    [
        ("package-lock.json", "npm"),  # no lockfile at all
        (".github/workflows/ci.yml", "actions"),  # no lockfile for the ecosystem
        ("/etc/package-lock.json", "npm"),
        ("../other/package-lock.json", "npm"),
    ],
)
def test_without_a_lockfile_to_read_there_is_no_answer(tmp_path: Path, manifest: str, ecosystem: str) -> None:
    assert kit_check.lock_versions(tmp_path, manifest, ecosystem, "minimatch") is None


@pytest.mark.parametrize(
    ("lockfile", "text"),
    [
        ("package-lock.json", "{oops"),
        ("package-lock.json", "[1]"),
        ("package-lock.json", '{"packages": [1]}'),
        ("uv.lock", "[[package]\n"),
        ("uv.lock", "package = [1]\n"),
        ("uv.lock", "\xff"),
    ],
)
def test_a_lockfile_that_cannot_be_read_is_no_answer(tmp_path: Path, lockfile: str, text: str) -> None:
    (tmp_path / lockfile).write_bytes(text.encode("latin-1"))
    ecosystem = "npm" if lockfile == "package-lock.json" else "pip"
    assert kit_check.lock_versions(tmp_path, lockfile, ecosystem, "minimatch") is None


def test_an_alert_is_fixed_here_when_every_copy_is_at_or_past_the_fix(tmp_path: Path) -> None:
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "9.0.7"},
            "node_modules/glob/node_modules/minimatch": {"version": "10.0.1"},
        },
    )
    assert kit_check.fixed_here(ALERT, tmp_path)
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "9.0.7"},
            "node_modules/glob/node_modules/minimatch": {"version": "9.0.6"},
        },
    )
    assert not kit_check.fixed_here(ALERT, tmp_path), "one copy below the fix: still open"


def _ranged(vulnerable: str, patched: str | None = "11.0.7") -> dict[str, Any]:
    alert = _alert("npm", "minimatch", "package-lock.json", patched)
    return {
        **alert,
        "security_vulnerability": {**alert["security_vulnerability"], "vulnerable_version_range": vulnerable},
    }


def test_only_the_copies_inside_the_vulnerable_range_count(tmp_path: Path) -> None:
    """keksdose's alert 76 (0.33.1): minimatch ``>= 11.0.0, <= 11.0.6``, every 11.x copy at
    11.0.10, and 3.1.5 and 5.1.9 for eslint — outside the range, so fixed. 0.33.0 held every
    copy to 11.0.7 and blocked every push."""
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "3.1.5"},
            "node_modules/glob/node_modules/minimatch": {"version": "11.0.10"},
            "node_modules/eslint/node_modules/minimatch": {"version": "5.1.9"},
        },
    )
    assert kit_check.fixed_here(_ranged(">= 11.0.0, <= 11.0.6"), tmp_path)
    assert kit_check.fixed_here(_ranged(">= 11.0.3, <= 11.0.7", patched="11.0.8"), tmp_path), "alert 75"
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "3.1.5"},
            "node_modules/glob/node_modules/minimatch": {"version": "11.0.6"},
        },
    )
    assert not kit_check.fixed_here(_ranged(">= 11.0.0, <= 11.0.6"), tmp_path), "one copy inside: still open"


def test_a_range_without_a_fix_published_is_fixed_when_no_copy_is_in_it(tmp_path: Path) -> None:
    _npm_lock(tmp_path / "package-lock.json", {"node_modules/minimatch": {"version": "2.0.0"}})
    assert kit_check.fixed_here(_ranged("> 2.0.0", patched=None), tmp_path)
    assert not kit_check.fixed_here(_ranged("= 2.0.0", patched=None), tmp_path)


def test_a_range_it_cannot_read_falls_back_to_the_first_patched_version(tmp_path: Path) -> None:
    _npm_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/minimatch": {"version": "3.1.5"},
            "node_modules/a/node_modules/minimatch": {"version": "11.0.10"},
        },
    )
    for unreadable in ("~11.0.0", ">= 11.0.0,", "between 11 and 12"):
        assert not kit_check.fixed_here(_ranged(unreadable), tmp_path), f"{unreadable!r}: 3.1.5 is below 11.0.7"
    assert not kit_check.fixed_here(_ranged("~11.0.0", patched=None), tmp_path), "neither: never fixed"


@pytest.mark.parametrize(
    ("version", "vulnerable", "inside"),
    [
        ("11.0.6", ">= 11.0.0, <= 11.0.6", True),
        ("11.0.7", ">= 11.0.0, <= 11.0.6", False),
        ("10.2.1", ">= 11.0.0, <= 11.0.6", False),
        ("4.17.20", "< 4.17.21", True),
        ("4.17.21", "< 4.17.21", False),
        ("2.0", "= 2.0.0", True),
        ("3.0.1", "> 3.0.0", True),
        ("1.2.3", ">=1.0,<1.5", True),
        ("1.2.3", "", None),
        ("1.2.3", "^1.0.0", None),
    ],
)
def test_the_vulnerable_range_reads_githubs_comparators(version: str, vulnerable: str, inside: bool | None) -> None:
    assert kit_check.in_vulnerable_range(version, vulnerable) is inside


def test_an_alert_whose_package_is_gone_from_the_lockfile_is_fixed_here(tmp_path: Path) -> None:
    _uv_lock(tmp_path / "backend" / "uv.lock", [("starlette", "0.47.2")])
    assert kit_check.fixed_here(_alert("pip", "python-jose", "backend/uv.lock", "3.4.0"), tmp_path)


@pytest.mark.parametrize(
    "alert",
    [
        _alert("npm", "minimatch", "package-lock.json", None),  # no fix published yet
        _alert("npm", "", "package-lock.json", "9.0.7"),
        {"dependency": None, "security_vulnerability": None},
        {},
    ],
)
def test_an_alert_without_its_facts_is_never_fixed_here(tmp_path: Path, alert: dict[str, Any]) -> None:
    _npm_lock(tmp_path / "package-lock.json", {})
    assert not kit_check.fixed_here(alert, tmp_path)


def test_an_alert_whose_lockfile_cannot_be_read_is_not_fixed_here(tmp_path: Path) -> None:
    (tmp_path / "package-lock.json").write_text("{oops")
    assert not kit_check.fixed_here(ALERT, tmp_path), "unreadable is not gone"


# --- the alerts ------------------------------------------------------------------------------


def test_the_alerts_are_one_gh_call_for_the_configured_or_the_checkouts_repository(tmp_path: Path) -> None:
    assert kit_check.alerts_command("Eifi1/kastlan") == [
        "gh",
        "api",
        "repos/Eifi1/kastlan/dependabot/alerts?state=open&per_page=100",
    ]
    assert kit_check.alerts_command()[2] == "repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100"
    tools = Tools({"gh api": (0, "[]", "")})
    kit_check.check_alerts("Eifi1/kastlan", tmp_path, run=tools, out=lambda _line: None)
    assert tools.calls == [(kit_check.alerts_command("Eifi1/kastlan"), tmp_path)], "gh runs in the checkout"


def test_no_open_alert_passes(tmp_path: Path) -> None:
    lines, out = _out()
    assert kit_check.check_alerts("Eifi1/app", tmp_path, run=Tools({"gh api": (0, "[]\n", "")}), out=out) == 0
    assert lines == ["✓ No open Dependabot alerts."]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((4, "", "error connecting to api.github.com\ncheck your internet connection"), "(gh: error connecting"),
        ((1, "", ""), "(gh: exit 1)"),
        ((127, "", "gh is not installed"), "(gh: gh is not installed)"),
        ((0, "<html>", ""), "gh's answer is no list of alerts: '<html>'"),
        ((0, '{"message": "Not Found"}', ""), "gh's answer is no list of alerts"),
        ((0, "[1]", ""), "gh's answer is no list of alerts"),
    ],
)
def test_alerts_that_cannot_be_had_warn_and_pass(tmp_path: Path, answer: tuple[int, str, str], said: str) -> None:
    lines, out = _out()
    assert kit_check.check_alerts("Eifi1/app", tmp_path, run=Tools({"gh api": answer}), out=out) == 0
    assert lines[0].startswith("⚠ Dependabot alerts not checked") and said in lines[0]


def test_an_open_alert_blocks_and_one_the_branch_fixes_does_not(tmp_path: Path) -> None:
    _npm_lock(tmp_path / "package-lock.json", {"node_modules/minimatch": {"version": "9.0.7"}})
    _uv_lock(tmp_path / "backend" / "uv.lock", [("urllib3", "1.26.4")])
    open_alert = {
        **_alert("pip", "urllib3", "backend/uv.lock", "2.6.0", number=8),
        "security_advisory": {"severity": "high", "summary": "urllib3 decompression"},
        "html_url": "https://github.com/example/app/security/dependabot/8",
    }
    lines, out = _out()
    gh = Tools({"gh api": (0, json.dumps([ALERT, open_alert]), "")})
    assert kit_check.check_alerts("Eifi1/app", tmp_path, run=gh, out=out) == 1
    assert lines == [
        "✓ 1 open alert(s) already fixed on this branch; they close once it is merged: minimatch",
        "✗ 1 open Dependabot alert(s) — fix before pushing:",
        "  - pip urllib3: high — urllib3 decompression (fixed in 2.6.0) "
        "https://github.com/example/app/security/dependabot/8",
    ]


def test_alerts_the_branch_fixes_all_pass(tmp_path: Path) -> None:
    _npm_lock(tmp_path / "package-lock.json", {"node_modules/minimatch": {"version": "10.0.3"}})
    lines, out = _out()
    gh = Tools({"gh api": (0, json.dumps([ALERT, {**ALERT, "number": 9}]), "")})
    assert kit_check.check_alerts("Eifi1/app", tmp_path, run=gh, out=out) == 0
    assert lines == ["✓ 2 open alert(s) already fixed on this branch; they close once it is merged: minimatch"]


def test_an_alert_of_another_shape_is_listed_as_well_as_it_reads(tmp_path: Path) -> None:
    lines, out = _out()
    assert kit_check.check_alerts("Eifi1/app", tmp_path, run=Tools({"gh api": (0, "[{}]", "")}), out=out) == 1
    assert lines[-1] == "  - None None: None — None (fixed in ?) "


# --- the updates -----------------------------------------------------------------------------


def test_npm_outdated_runs_over_the_workspaces_where_there_are_some() -> None:
    assert kit_check.npm_command(workspaces=False) == ["npm", "outdated", "--json"]
    assert kit_check.npm_command(workspaces=True) == [
        "npm",
        "outdated",
        "--json",
        "--workspaces",
        "--include-workspace-root",
    ]


def test_npm_reports_minor_and_patch_and_the_newest_within_the_major() -> None:
    report = {
        "vite": {"current": "7.1.5", "wanted": "7.1.5", "latest": "7.2.0"},
        "@eslint/js": {"current": "9.39.5", "wanted": "9.39.5", "latest": "10.0.1"},
        "typescript": {"current": "5.8.2", "wanted": "5.9.3", "latest": "6.0.1"},
        "jsdom": {"current": "29.0.0", "wanted": "30.0.1", "latest": "30.1.0"},
        "react": {"current": "19.1.0", "latest": "19.1.0"},
        "eslint": {"current": "9.0.0", "latest": "10.0.0"},
        "missing": {"wanted": "1.0.0", "latest": "1.0.0"},
        "@eifi1/ui-kit": [
            {"current": "0.61.0", "wanted": "0.61.0", "latest": "0.66.4", "dependent": "frontend"},
            {"current": "0.61.0", "wanted": "0.61.0", "latest": "0.66.4", "dependent": "showcase"},
        ],
        "zod": [
            {"current": "4.1.0", "latest": "4.1.0", "dependent": "frontend"},
            {"current": "4.0.0", "latest": "4.1.0", "dependent": "showcase"},
            {"current": "3.9.0", "latest": "4.1.0", "dependent": "admin"},
        ],
    }
    assert kit_check.npm_updates(report, {}) == [
        "npm  @eifi1/ui-kit 0.61.0 → 0.66.4",
        "npm  typescript 5.8.2 → 5.9.3",
        "npm  vite 7.1.5 → 7.2.0",
        "npm  zod 4.0.0 → 4.1.0",
    ]
    held = kit_check.npm_updates(report, {"@eifi1/ui-kit": "*", "vite": "7.2"}, where="frontend")
    assert held == ["npm  frontend: typescript 5.8.2 → 5.9.3", "npm  frontend: zod 4.0.0 → 4.1.0"]


def test_the_direct_python_dependencies_are_the_runtime_the_extras_and_every_group() -> None:
    pyproject = {
        "project": {
            "dependencies": ["fastapi>=0.115,<0.137", "eifi1-server-kit[billing,fastapi]", "Pydantic_Settings ~= 2.7"],
            "optional-dependencies": {"images": ["pillow>=11.0.0"]},
        },
        "dependency-groups": {
            "dev": ["pytest>=8.3", {"include-group": "lint"}, "  ruff ; python_version >= '3.14'"],
            "lint": ["mypy (>=1.18)"],
        },
    }
    assert kit_check.direct_python_dependencies(pyproject) == {
        "fastapi",
        "eifi1-server-kit",
        "pydantic-settings",
        "pillow",
        "pytest",
        "ruff",
        "mypy",
    }
    assert kit_check.direct_python_dependencies({}) == set()


def test_uv_reports_the_direct_dependencies_minor_and_patch() -> None:
    report: list[dict[str, Any]] = [
        {"name": "anyio", "version": "4.14.2", "latest_version": "4.16.0", "latest_filetype": "wheel"},
        {"name": "fastapi", "version": "0.136.1", "latest_version": "0.140.0", "latest_filetype": "wheel"},
        {"name": "Pydantic_Settings", "version": "2.7.0", "latest_version": "2.11.0", "latest_filetype": "wheel"},
        {"name": "alembic", "version": "1.20.0", "latest_version": "1.20.1", "latest_filetype": "wheel"},
        {"name": "pytest", "version": "8.4.2", "latest_version": "9.0.0", "latest_filetype": "wheel"},
        {"name": "ruff", "version": None, "latest_version": "0.14.0"},
    ]
    direct = {"fastapi", "pydantic-settings", "alembic", "pytest", "ruff"}
    assert kit_check.python_updates(report, direct, {}) == [
        "uv   alembic 1.20.0 → 1.20.1",
        "uv   fastapi 0.136.1 → 0.140.0",
        "uv   pydantic-settings 2.7.0 → 2.11.0",
    ]
    held = kit_check.python_updates(report, direct, {"FastAPI": "0.137", "pydantic_settings": "*"})
    assert held == ["uv   alembic 1.20.0 → 1.20.1"], "holds by the normalised name"


def _project(tmp_path: Path, package_json: object | None = None, pyproject: str = "") -> Path:
    (tmp_path / "pyproject.toml").write_text(pyproject or '[project]\nname = "app"\ndependencies = ["fastapi"]\n')
    if package_json is not None:
        (tmp_path / "package.json").write_text(json.dumps(package_json))
    return tmp_path


UV_OUTDATED = json.dumps([{"name": "fastapi", "version": "0.136.1", "latest_version": "0.136.3"}])
NPM_OUTDATED = json.dumps({"vite": {"current": "7.1.5", "wanted": "7.1.5", "latest": "7.2.0"}})


def _report(
    project: Path, tools: Tools, config: kit_check.DependencyCheckConfig | None = None, top: Path | None = None
) -> tuple[list[str], list[str]]:
    lines, out = _out()
    found = kit_check.report_updates(
        config or kit_check.DependencyCheckConfig(),
        project,
        top or project,
        kit_check.read_pyproject(project),
        run=tools,
        out=out,
    )
    return found, lines


def test_the_report_lists_npms_and_uvs_lines_under_one_heading(tmp_path: Path) -> None:
    project = _project(tmp_path, {"name": "app", "workspaces": ["frontend"]})
    tools = Tools({"npm outdated": (1, NPM_OUTDATED, ""), "uv pip": (0, UV_OUTDATED, "")})
    found, lines = _report(project, tools)
    assert found == ["npm  vite 7.1.5 → 7.2.0", "uv   fastapi 0.136.1 → 0.136.3"]
    assert lines == [
        "ℹ 2 minor/patch update(s) available — not blocking; take them in the next round:",
        "  npm  vite 7.1.5 → 7.2.0",
        "  uv   fastapi 0.136.1 → 0.136.3",
    ]
    assert tools.calls == [
        (kit_check.npm_command(workspaces=True), tmp_path),
        (["uv", "pip", "list", "--outdated", "--format", "json"], tmp_path),
    ]


def test_each_configured_npm_project_runs_on_its_own(tmp_path: Path) -> None:
    """kastlan's shape: a task runner at the top and the SPA, each with its own lockfile."""
    project = _project(tmp_path, {"name": "app"})
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text('{"name": "spa"}')
    tools = Tools({"npm outdated": (1, NPM_OUTDATED, ""), "uv pip": (0, "[]", "")})
    found, _ = _report(project, tools, kit_check.DependencyCheckConfig(npm=(".", "frontend")))
    assert found == ["npm  vite 7.1.5 → 7.2.0", "npm  frontend: vite 7.1.5 → 7.2.0"]
    assert [cwd for _argv, cwd in tools.calls[:2]] == [tmp_path, tmp_path / "frontend"]
    assert tools.calls[0][0] == kit_check.npm_command(workspaces=False)


def test_the_npm_project_is_found_at_the_repositorys_top(tmp_path: Path) -> None:
    """keksdose's shape: the uv project in backend/, the npm workspaces at the top."""
    (tmp_path / "package.json").write_text('{"workspaces": ["frontend"]}')
    backend = tmp_path / "backend"
    backend.mkdir()
    _project(backend)
    tools = Tools({"npm outdated": (0, "{}", ""), "uv pip": (0, "[]", "")})
    found, lines = _report(backend, tools, top=tmp_path)
    assert found == [] and lines == ["✓ Direct dependencies are current (minor/patch)."]
    assert tools.calls == [
        (kit_check.npm_command(workspaces=True), tmp_path),
        (["uv", "pip", "list", "--outdated", "--format", "json"], backend),
    ]


def test_without_a_package_json_at_the_top_there_is_no_npm_project(tmp_path: Path) -> None:
    tools = Tools({"uv pip": (0, "[]", "")})
    _, lines = _report(_project(tmp_path), tools)
    assert [argv[0] for argv, _cwd in tools.calls] == ["uv"]
    assert lines == ["✓ Direct dependencies are current (minor/patch)."]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((127, "", "npm is not installed"), "⚠ npm outdated (.) gave no answer: npm is not installed"),
        ((2, "", ""), "⚠ npm outdated (.) gave no answer: exit 2"),
        ((1, "npm warn config", ""), "⚠ npm outdated (.) gave no answer: npm warn config"),
        ((1, '{"error": {"code": "ENOWORKSPACES", "summary": "no workspaces"}}', ""), "gave no answer"),
        ((1, '{"vite": "7.2.0"}', ""), "gave no answer"),
        ((1, '{"vite": ["7.2.0"]}', ""), "gave no answer"),
        ((1, "[]", ""), "gave no answer"),
    ],
)
def test_npm_without_an_answer_warns_and_the_rest_still_reports(
    tmp_path: Path, answer: tuple[int, str, str], said: str
) -> None:
    tools = Tools({"npm outdated": answer, "uv pip": (0, UV_OUTDATED, "")})
    found, lines = _report(_project(tmp_path, {"name": "app"}), tools)
    assert found == ["uv   fastapi 0.136.1 → 0.136.3"]
    assert said in lines[0]


def test_a_dependency_named_error_is_still_a_package(tmp_path: Path) -> None:
    outdated = json.dumps({"error": {"current": "1.0.0", "wanted": "1.0.0", "latest": "1.1.0"}})
    tools = Tools({"npm outdated": (1, outdated, ""), "uv pip": (0, "[]", "")})
    found, _ = _report(_project(tmp_path, {"name": "app"}), tools)
    assert found == ["npm  error 1.0.0 → 1.1.0"]


def test_a_configured_npm_project_without_a_package_json_warns(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "package.json").write_text("{oops")
    tools = Tools({"uv pip": (0, "[]", "")})
    _, lines = _report(project, tools, kit_check.DependencyCheckConfig(npm=("frontend", "broken")))
    assert lines == [
        "⚠ npm outdated (frontend) skipped: no package.json to read there.",
        "⚠ npm outdated (broken) skipped: no package.json to read there.",
    ], "nothing claims the dependencies are current"


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((2, "", "error: No virtual environment found"), "⚠ uv pip list gave no answer: error: No virtual environment"),
        ((0, "", ""), "⚠ uv pip list gave no answer: exit 0"),
        ((0, "{}", ""), "⚠ uv pip list gave no answer: {}"),
        ((0, "[1]", ""), "⚠ uv pip list gave no answer: [1]"),
    ],
)
def test_uv_without_an_answer_warns(tmp_path: Path, answer: tuple[int, str, str], said: str) -> None:
    tools = Tools({"npm outdated": (1, NPM_OUTDATED, ""), "uv pip": answer})
    found, lines = _report(_project(tmp_path, {"name": "app"}), tools)
    assert found == ["npm  vite 7.1.5 → 7.2.0"]
    assert lines[0].startswith(said)


# --- the run ---------------------------------------------------------------------------------


def test_a_tool_runs_without_input_in_its_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs, argv=argv)
        return subprocess.CompletedProcess(argv, 1, "{}", "warn")

    monkeypatch.setattr(subprocess, "run", run)
    assert kit_check.run_command(("npm", "outdated"), tmp_path) == (1, "{}", "warn")
    assert seen["argv"] == ["npm", "outdated"] and seen["cwd"] == tmp_path
    assert seen["stdin"] is subprocess.DEVNULL and seen["timeout"] == 120 and seen["check"] is False


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        (FileNotFoundError(2, "No such file"), (127, "", "gh is not installed")),
        (subprocess.TimeoutExpired(["gh"], 120), (124, "", "gh did not answer within 2 minutes")),
        (PermissionError(13, "Permission denied"), (126, "", "gh: [Errno 13] Permission denied")),
    ],
)
def test_a_tool_missing_hanging_or_refused_is_an_exit_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception, answer: tuple[int, str, str]
) -> None:
    def run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise error

    monkeypatch.setattr(subprocess, "run", run)
    assert kit_check.run_command(["gh", "api"], tmp_path) == answer


def test_the_check_blocks_on_an_alert_and_still_reports(tmp_path: Path) -> None:
    backend = tmp_path / "backend"
    backend.mkdir()
    _project(backend, pyproject='[project]\nname = "app"\ndependencies = ["fastapi"]\n\n'
             '[tool.eifi1-server-kit.dependency-check]\nrepo = "Eifi1/app"\n')  # fmt: skip
    (tmp_path / "package.json").write_text('{"name": "app"}')
    tools = Tools(
        {
            "git rev-parse": (0, f"{tmp_path}\n", ""),
            "gh api": (0, json.dumps([ALERT]), ""),
            "npm outdated": (1, NPM_OUTDATED, ""),
            "uv pip": (0, UV_OUTDATED, ""),
        }
    )
    lines, out = _out()
    assert kit_check.check(backend, run=tools, out=out) == 1
    assert lines[0] == "✗ 1 open Dependabot alert(s) — fix before pushing:"
    assert lines[-2:] == ["  npm  vite 7.1.5 → 7.2.0", "  uv   fastapi 0.136.1 → 0.136.3"]
    assert [(argv[:2], cwd) for argv, cwd in tools.calls] == [
        (["git", "rev-parse"], backend),
        (["gh", "api"], tmp_path),
        (["npm", "outdated"], tmp_path),
        (["uv", "pip"], backend),
    ]
    assert tools.calls[1][0] == kit_check.alerts_command("Eifi1/app")


def test_outside_a_git_checkout_the_project_is_the_top(tmp_path: Path) -> None:
    tools = Tools({"gh api": (0, "[]", ""), "uv pip": (0, "[]", "")})
    lines, out = _out()
    assert kit_check.check(_project(tmp_path), run=tools, out=out) == 0
    assert lines == ["✓ No open Dependabot alerts.", "✓ Direct dependencies are current (minor/patch)."]
    assert tools.calls[1] == (kit_check.alerts_command(), tmp_path)


def test_a_configuration_that_cannot_be_read_stops_the_check(tmp_path: Path) -> None:
    _project(tmp_path, pyproject='[tool.eifi1-server-kit.dependency-check]\nhold = {fastapi = "0.137"}\n')
    tools = Tools({})
    lines, out = _out()
    assert kit_check.check(tmp_path, run=tools, out=out) == 2
    assert lines == ["✗ The dependency check cannot run: [tool.eifi1-server-kit.dependency-check] has no key hold: "
                     "repo, npm and holds"]  # fmt: skip
    assert tools.calls == [], "nothing ran"
    assert kit_check.check(tmp_path / "nowhere", run=tools, out=out) == 2


def test_the_command_line_checks_the_project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[Path] = []

    def fake_check(project: Path, **_kwargs: Any) -> int:
        seen.append(project)
        return 1

    monkeypatch.setattr(kit_check, "check", fake_check)
    monkeypatch.delenv(kit_check.SKIP_VARIABLE, raising=False)
    assert kit_check.main(["--project", str(tmp_path)]) == 1
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(kit_check.SKIP_VARIABLE, "0")
    assert kit_check.main([]) == 1
    assert seen == [tmp_path, tmp_path], "the working directory by default; 0 is no skip"


def test_skip_dependency_check_skips_it(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(kit_check, "check", lambda *_a, **_k: pytest.fail("the check ran"))
    monkeypatch.setenv(kit_check.SKIP_VARIABLE, "1")
    assert kit_check.main([]) == 0
    assert capsys.readouterr().out == "Dependency check skipped (SKIP_DEPENDENCY_CHECK).\n"


def test_a_bad_flag_is_a_broken_call(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        kit_check.main(["--repo", "Eifi1/app"])
    assert stopped.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


# --- the top level from a hook (0.34.2) -----------------------------------------------------


def test_a_hooks_git_dir_without_a_work_tree_discovers_the_top_first(tmp_path: Path) -> None:
    backend = tmp_path / "backend"
    tools = Tools({"env -u": (0, f"{tmp_path}\n", "")})
    environ = {"GIT_DIR": "/repo/.git/worktrees/kit"}
    assert kit_check.top_level(backend, run=tools, environ=environ) == tmp_path
    assert tools.calls == [
        (
            [
                "env",
                "-u",
                "GIT_DIR",
                "-u",
                "GIT_WORK_TREE",
                "-u",
                "GIT_INDEX_FILE",
                "git",
                "rev-parse",
                "--show-toplevel",
            ],
            backend,
        )
    ]


def test_without_env_the_plain_ask_still_answers(tmp_path: Path) -> None:
    tools = Tools({"env -u": (127, "", "env is not installed"), "git rev-parse": (0, f"{tmp_path}\n", "")})
    assert kit_check.top_level(tmp_path / "backend", run=tools, environ={"GIT_DIR": ".git"}) == tmp_path
    assert [argv[0] for argv, _ in tools.calls] == ["env", "git"]


@pytest.mark.parametrize("environ", [{}, {"GIT_DIR": "/r/.git", "GIT_WORK_TREE": "/r"}])
def test_a_set_work_tree_or_no_git_dir_asks_git_as_it_is(tmp_path: Path, environ: dict[str, str]) -> None:
    tools = Tools({"git rev-parse": (0, f"{tmp_path}\n", "")})
    assert kit_check.top_level(tmp_path / "backend", run=tools, environ=environ) == tmp_path
    assert [argv[:2] for argv, _ in tools.calls] == [["git", "rev-parse"]]


def test_outside_a_repo_the_project_is_the_top(tmp_path: Path) -> None:
    tools = Tools({"env -u": (128, "", "not a git repository"), "git rev-parse": (128, "", "not a git repository")})
    assert kit_check.top_level(tmp_path, run=tools, environ={"GIT_DIR": ".git"}) == tmp_path


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def test_a_worktrees_pre_push_finds_the_worktree_from_its_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kurvenschmiede's push: git hands a worktree's pre-push its GIT_DIR, the check runs in
    backend/; before 0.34.2 the top level came back as backend/ and the lock was not found."""
    main = tmp_path / "main"
    (main / "backend").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(main))
    (main / "package-lock.json").write_text("{}")
    (main / "backend" / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    _git(main, "add", "-A")
    _git(main, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init")
    tree = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", str(tree), "-b", "feature")
    monkeypatch.setenv("GIT_DIR", _git(tree, "rev-parse", "--absolute-git-dir"))
    backend = tree / "backend"
    plain = kit_check.run_command(["git", "rev-parse", "--show-toplevel"], backend)
    assert Path(plain[1].strip()).resolve() == backend.resolve()  # the bug, as git answers it
    assert kit_check.top_level(backend).resolve() == tree.resolve()
