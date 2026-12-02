"""Dependabot, locally — the check before a push: GitHub's open Dependabot ALERTS block it, newer
minor and patch versions of the direct dependencies are a REPORT. Standard library only.

keksdose's ``scripts/check-dependencies.py`` (Marcel, 2026-10-16: Dependabot's version-update PRs
switched off, their CI cost keksdose 43 % of its Actions minutes), copied by Kurvenschmiede,
Staunlabor, kastlan and this repository and drifted; one module since 0.33, each app's
differences its configuration. The app's pre-push hook runs it from the app's uv project — the
directory of its ``pyproject.toml`` — with the app's own Python (``tomllib``, and the kit
installed)::

    uv run --directory backend --frozen python -I -m eifi1_server_kit.dependency_check </dev/null || exit 1

**Exit 0**: nothing blocks (the update report never does). **Exit 1**: an open alert this branch
does not fix. **Exit 2**: the configuration cannot be read, or a bad flag — never a pass.
``SKIP_DEPENDENCY_CHECK=1`` skips the whole check.

1. **The alerts** are one ``gh api`` call (:func:`alerts_command`). Offline, without ``gh`` or its
   login, the check warns and passes: the gate's own audits (:mod:`eifi1_server_kit.dependency_audit`,
   ``npm audit``) need no GitHub. GitHub files an alert against the default branch's lockfiles,
   so it stays open until the fix is merged, and it blocked the very push carrying the fix
   (keksdose, 2026-10-23: 52 alerts, every one fixed on the branch). An alert passes when the
   lockfile nearest its manifest in this checkout (:data:`LOCKFILES`) holds no copy of the
   package inside the alert's vulnerable range, or no longer holds it (:func:`fixed_here`,
   kastlan's and keksdose's rule); a lockfile that cannot be read never counts as fixed.
2. **The updates**: ``npm outdated`` in each npm project — with ``--workspaces
   --include-workspace-root`` where its ``package.json`` names workspaces — and ``uv pip list
   --outdated`` in the uv project, for its DIRECT dependencies: ``[project] dependencies``, the
   extras and every dependency group. A major is left out, read as Dependabot's semver-major
   ignore reads it (the first number: a 0.x minor is an update), but npm's newest within the
   current major (``wanted``) is still a line. A held package (:func:`held`) is left out. A tool
   that gives no answer prints a warning; the report never blocks.
3. **The configuration** is the uv project's ``pyproject.toml``, :data:`TABLE`
   (:func:`load_config`) — a table rather than flags, so the hook's line is the same in every app
   and each hold keeps its reason beside it::

       [tool.eifi1-server-kit.dependency-check]
       repo = "Eifi1/kastlan"   # default: the checkout's GitHub repository, as gh resolves it
       npm = [".", "frontend"]  # from the repository's top; default "." when it has a package.json

       [tool.eifi1-server-kit.dependency-check.holds]
       "@eifi1/ui-kit" = "*"    # never proposed: adopted in kit rounds, not as a bump
       fastapi = "0.137"        # the first version NOT to propose: 0.137 breaks a metric label

This replaces Dependabot's npm and uv version-update PRs; the GitHub Actions pins and the Docker
base images keep their monthly Dependabot PR, which no local tool lists.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, TypeGuard

__all__ = [
    "CHECKOUT_REPOSITORY",
    "LOCKFILES",
    "NEVER",
    "SKIP_VARIABLE",
    "TABLE",
    "ConfigError",
    "DependencyCheckConfig",
    "Runner",
    "alerts_command",
    "check",
    "check_alerts",
    "direct_python_dependencies",
    "fixed_here",
    "held",
    "load_config",
    "lock_versions",
    "main",
    "normalize",
    "npm_command",
    "npm_updates",
    "python_updates",
    "read_pyproject",
    "report_updates",
    "run_command",
    "top_level",
    "version_key",
]

#: Set (to anything but ``0``), the whole check is skipped.
SKIP_VARIABLE = "SKIP_DEPENDENCY_CHECK"
#: The configuration's table in the uv project's ``pyproject.toml``: ``[tool.<TABLE>]``.
TABLE = "eifi1-server-kit.dependency-check"
#: The default ``repo``: gh's own placeholders, filled from the checkout's GitHub remote.
CHECKOUT_REPOSITORY = "{owner}/{repo}"
#: The lockfile an alert's ecosystem resolves in, looked for from its manifest's directory up.
LOCKFILES: Mapping[str, str] = {"npm": "package-lock.json", "pip": "uv.lock"}
#: A hold that never proposes a version: a package adopted in rounds, never as a bump.
NEVER = "*"

#: A tool run: argv and its working directory in, (exit code, stdout, stderr) out — a seam for
#: the tests.
type Runner = Callable[[Sequence[str], Path], tuple[int, str, str]]

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_HOLD = re.compile(r"\d+(?:\.\d+)*")
_RELEASE = re.compile(r"v?(\d+(?:\.\d+)*)")
_NAME_END = re.compile(r"[\s\[<>=!~;@(]")


# --- the tools -----------------------------------------------------------------------------


def run_command(argv: Sequence[str], cwd: Path) -> tuple[int, str, str]:
    """Run ``argv`` in ``cwd``, no input, two minutes at most; a missing tool is exit 127, one
    that hangs 124, as a shell says."""
    try:
        done = subprocess.run(
            list(argv), cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False
        )
    except FileNotFoundError:
        return 127, "", f"{argv[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]} did not answer within 2 minutes"
    except OSError as exc:
        return 126, "", f"{argv[0]}: {exc}"
    return done.returncode, done.stdout, done.stderr


# --- versions and names --------------------------------------------------------------------


def version_key(text: str) -> tuple[int, ...]:
    """A version's release numbers, for comparing: ``"1.2.0"`` and ``"1.2"`` are equal
    (trailing zeros dropped), a suffix (``-beta.1``, ``rc1``) is ignored, ``()`` for none."""
    match = _RELEASE.match(text.strip())
    parts = [int(part) for part in match[1].split(".")] if match else []
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


_COMPARATOR = re.compile(r"\s*(>=|<=|>|<|=)\s*(\S+)\s*")


def in_vulnerable_range(version: str, vulnerable: str) -> bool | None:
    """Does ``version`` lie in an alert's ``vulnerable_version_range``? GitHub writes it as
    comma-separated comparators (``>= 11.0.0, <= 11.0.6``, ``< 4.17.21``, ``= 2.0.0``), one
    syntax for npm and pip; every one must hold. ``None`` when the range cannot be read."""
    clauses = [_COMPARATOR.fullmatch(clause) for clause in vulnerable.split(",")]
    if not clauses or any(clause is None for clause in clauses):
        return None
    have = version_key(version)
    holds = {
        ">=": lambda bound: have >= bound,
        "<=": lambda bound: have <= bound,
        ">": lambda bound: have > bound,
        "<": lambda bound: have < bound,
        "=": lambda bound: have == bound,
    }
    return all(holds[clause[1]](version_key(clause[2])) for clause in clauses if clause is not None)


def _major(text: str) -> int:
    return (version_key(text) or (0,))[0]


def normalize(name: str) -> str:
    """A Python package's name as PEP 503 compares it: lowercase, ``-_.`` runs as one ``-``."""
    return re.sub(r"[-_.]+", "-", name).lower()


def held(holds: Mapping[str, str], name: str, current: str, latest: str) -> bool:
    """Is ``latest`` held back? :data:`NEVER` holds every version; a version holds from itself
    on while the app is still below it (an app already past its hold has moved on)."""
    hold = holds.get(name)
    if hold is None:
        return False
    return hold == NEVER or version_key(latest) >= version_key(hold) > version_key(current)


# --- the configuration ---------------------------------------------------------------------


class ConfigError(Exception):
    """The configuration cannot be read: exit 2, never a pass."""


@dataclass(frozen=True)
class DependencyCheckConfig:
    """One app's differences: its GitHub repository, its npm projects and its holds."""

    #: ``owner/name``; by default the checkout's, as gh resolves it.
    repo: str = CHECKOUT_REPOSITORY
    #: The npm projects, from the repository's top; ``None``: ``"."`` when it has a package.json.
    npm: tuple[str, ...] | None = None
    #: name → the first version NOT to propose (:data:`NEVER`: none at all).
    holds: Mapping[str, str] = field(default_factory=dict)


def read_pyproject(project: Path) -> dict[str, Any]:
    """The uv project's ``pyproject.toml``, or :class:`ConfigError`."""
    path = project / "pyproject.toml"
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"no pyproject.toml to read in {project}: run it from the app's uv project") from exc
    except ValueError as exc:
        raise ConfigError(f"{path} is not TOML: {exc}") from exc


def load_config(pyproject: Mapping[str, Any]) -> DependencyCheckConfig:
    """The :data:`TABLE` of a parsed ``pyproject.toml``; none is the defaults. A key it does not
    know, or a value of the wrong shape, is :class:`ConfigError` — a misspelt hold must not
    silently propose what it was meant to hold."""
    table: Any = pyproject.get("tool", {})
    for key in TABLE.split("."):
        table = table.get(key, {}) if isinstance(table, dict) else None
    if not isinstance(table, dict):
        raise ConfigError(f"[tool.{TABLE}] is not a table")
    unknown = sorted(set(table) - {"repo", "npm", "holds"})
    if unknown:
        raise ConfigError(f"[tool.{TABLE}] has no key {', '.join(unknown)}: repo, npm and holds")
    repo = table.get("repo", CHECKOUT_REPOSITORY)
    if repo != CHECKOUT_REPOSITORY and not (isinstance(repo, str) and _REPOSITORY.fullmatch(repo)):
        raise ConfigError(f"[tool.{TABLE}] repo is owner/name: {repo!r}")
    npm = table.get("npm")
    if npm is not None and not (
        isinstance(npm, list)
        and all(isinstance(where, str) and where and not PurePosixPath(where).is_absolute() for where in npm)
    ):
        raise ConfigError(f"[tool.{TABLE}] npm is a list of directories from the repository's top: {npm!r}")
    holds = table.get("holds", {})
    if not isinstance(holds, dict) or not all(
        isinstance(hold, str) and (hold == NEVER or _HOLD.fullmatch(hold)) for hold in holds.values()
    ):
        raise ConfigError(f'[tool.{TABLE}.holds] maps a name to "*" or the first version not to propose: {holds!r}')
    return DependencyCheckConfig(repo=repo, npm=None if npm is None else tuple(npm), holds=dict(holds))


# --- the alerts ----------------------------------------------------------------------------


def alerts_command(repo: str = CHECKOUT_REPOSITORY) -> list[str]:
    """The repository's open Dependabot alerts, as gh fetches them."""
    return ["gh", "api", f"repos/{repo}/dependabot/alerts?state=open&per_page=100"]


def lock_versions(top: Path, manifest: str, ecosystem: str, name: str) -> list[str] | None:
    """Every version of ``name`` the lockfile nearest ``manifest`` resolves (from the manifest's
    directory up to ``top``), nested copies included; ``None`` when there is no lockfile for the
    ecosystem or it cannot be read — not "gone", so the alert blocks."""
    lockfile = LOCKFILES.get(ecosystem)
    path = PurePosixPath(manifest)
    if lockfile is None or path.is_absolute() or ".." in path.parts:
        return None
    candidates = [top / here / lockfile for here in (path.parent, *path.parent.parents)]
    found = [candidate for candidate in candidates if candidate.is_file()]
    if not found:
        return None
    try:
        text = found[0].read_text(encoding="utf-8")
        if ecosystem == "npm":
            packages = json.loads(text).get("packages", {})
            return [
                info["version"]
                for key, info in packages.items()
                if (key == f"node_modules/{name}" or key.endswith(f"/node_modules/{name}"))
                and isinstance(info, dict)
                and isinstance(info.get("version"), str)
            ]
        wanted = normalize(name)
        return [
            package["version"]
            for package in tomllib.loads(text).get("package", [])
            if normalize(str(package.get("name", ""))) == wanted and isinstance(package.get("version"), str)
        ]
    except OSError, ValueError, AttributeError:
        return None


def fixed_here(alert: Mapping[str, Any], top: Path) -> bool:
    """Does this checkout already fix the alert? No copy of the package in the lockfile nearest
    the alert's manifest lies in the alert's vulnerable range, or the package is gone from it.

    Only the copies INSIDE the range count (0.33.1, keksdose's alert 76): minimatch
    ``>= 11.0.0, <= 11.0.6`` with every 11.x copy at 11.0.10 is fixed, though the lock also
    holds minimatch 3.1.5 and 5.1.9 for eslint — 0.33.0 held every copy to the first patched
    version and blocked every push until the default branch's lock changed, which only a push
    could do. An alert without a range it can read falls back to that rule: every copy at or
    past the first patched version. Without either, a lockfile or a readable one: no."""
    dependency = alert.get("dependency") or {}
    package = dependency.get("package") or {}
    vulnerability = alert.get("security_vulnerability") or {}
    patched = (vulnerability.get("first_patched_version") or {}).get("identifier")
    vulnerable = vulnerability.get("vulnerable_version_range")
    facts = [package.get("ecosystem"), package.get("name"), dependency.get("manifest_path")]
    strings = [fact for fact in facts if isinstance(fact, str) and fact]
    if len(strings) != len(facts):
        return False
    ecosystem, name, manifest = strings
    versions = lock_versions(top, manifest, ecosystem, name)
    if versions is None:
        return False
    if isinstance(vulnerable, str) and vulnerable.strip():
        inside = [in_vulnerable_range(version, vulnerable) for version in versions]
        if None not in inside:
            return not any(inside)
    if isinstance(patched, str) and patched:
        return all(version_key(version) >= version_key(patched) for version in versions)
    return False


def _alert_line(alert: Mapping[str, Any]) -> str:
    package = (alert.get("dependency") or {}).get("package") or {}
    advisory = alert.get("security_advisory") or {}
    fix = ((alert.get("security_vulnerability") or {}).get("first_patched_version") or {}).get("identifier", "?")
    return (
        f"  - {package.get('ecosystem')} {package.get('name')}: {advisory.get('severity')} — "
        f"{advisory.get('summary')} (fixed in {fix}) {alert.get('html_url', '')}"
    )


def check_alerts(repo: str, top: Path, *, run: Runner = run_command, out: Callable[[str], None] = print) -> int:
    """The blocking half: 1 for an open alert this checkout does not fix, else 0 — also when the
    alerts cannot be had, said in a warning."""
    code, stdout, stderr = run(alerts_command(repo), top)
    if code != 0:
        out(f"⚠ Dependabot alerts not checked (gh: {stderr.strip()[:120] or f'exit {code}'}).")
        return 0
    try:
        found = json.loads(stdout or "[]")
    except ValueError:
        found = None
    if not isinstance(found, list) or not all(isinstance(alert, dict) for alert in found):
        out(f"⚠ Dependabot alerts not checked (gh's answer is no list of alerts: {stdout.strip()[:120]!r}).")
        return 0
    if not found:
        out("✓ No open Dependabot alerts.")
        return 0
    fixed = [alert for alert in found if fixed_here(alert, top)]
    if fixed:
        names = sorted({str(((alert.get("dependency") or {}).get("package") or {}).get("name")) for alert in fixed})
        out(
            f"✓ {len(fixed)} open alert(s) already fixed on this branch; they close once it is merged: {', '.join(names)}"
        )
    blocking = [alert for alert in found if alert not in fixed]
    if not blocking:
        return 0
    out(f"✗ {len(blocking)} open Dependabot alert(s) — fix before pushing:")
    for alert in blocking:
        out(_alert_line(alert))
    return 1


# --- the updates ---------------------------------------------------------------------------


def npm_command(*, workspaces: bool) -> list[str]:
    """``npm outdated`` as JSON; over every workspace and the root where the project has them."""
    return ["npm", "outdated", "--json", *(("--workspaces", "--include-workspace-root") if workspaces else ())]


def npm_updates(report: Mapping[str, Any], holds: Mapping[str, str], where: str = ".") -> list[str]:
    """``npm outdated --json``'s report → a line per package with a newer minor or patch: the
    latest within the current major, else npm's ``wanted`` when it is newer and in that major.
    A package listed once per workspace (a list) gets one line."""
    prefix = "" if where == "." else f"{where}: "
    lines: list[str] = []
    for name, info in sorted(report.items()):
        for entry in info if isinstance(info, list) else [info]:
            current, latest = entry.get("current"), entry.get("latest")
            if not isinstance(current, str) or not isinstance(latest, str) or current == latest:
                continue
            if _major(latest) != _major(current):
                wanted = entry.get("wanted")
                if not isinstance(wanted, str) or wanted == current or _major(wanted) != _major(current):
                    continue
                latest = wanted
            if held(holds, name, current, latest):
                continue
            lines.append(f"npm  {prefix}{name} {current} → {latest}")
            break
    return lines


def direct_python_dependencies(pyproject: Mapping[str, Any]) -> set[str]:
    """The direct dependencies' names, normalised: ``[project] dependencies``, every extra and
    every dependency group (an ``include-group`` is no name)."""
    project = pyproject.get("project", {})
    specs: list[object] = [*project.get("dependencies", [])]
    for extra in project.get("optional-dependencies", {}).values():
        specs += extra
    for group in pyproject.get("dependency-groups", {}).values():
        specs += group
    return {normalize(_NAME_END.split(spec.strip(), maxsplit=1)[0]) for spec in specs if isinstance(spec, str)}


def python_updates(report: Sequence[Mapping[str, Any]], direct: set[str], holds: Mapping[str, str]) -> list[str]:
    """``uv pip list --outdated --format json``'s report → a line per DIRECT dependency with a
    newer minor or patch (uv lists only the latest, so a major hides the minors below it)."""
    by_name = {normalize(name): hold for name, hold in holds.items()}
    lines: list[str] = []
    for package in sorted(report, key=lambda package: normalize(str(package.get("name", "")))):
        name = normalize(str(package.get("name", "")))
        current, latest = package.get("version"), package.get("latest_version")
        if name not in direct or not isinstance(current, str) or not isinstance(latest, str):
            continue
        if _major(latest) != _major(current) or held(by_name, name, current, latest):
            continue
        lines.append(f"uv   {name} {current} → {latest}")
    return lines


def _npm_report(report: object) -> TypeGuard[dict[str, Any]]:
    """Is it npm's report — an object of packages, each an entry or a list of them — rather than
    its error object (``{"error": {"code", "summary"}}``)?"""
    if not isinstance(report, dict):
        return False
    error = report.get("error")
    if isinstance(error, dict) and "summary" in error and "latest" not in error:
        return False
    entries = [entry for info in report.values() for entry in (info if isinstance(info, list) else [info])]
    return all(isinstance(entry, dict) for entry in entries)


def _npm_lines(
    where: str, top: Path, holds: Mapping[str, str], run: Runner, out: Callable[[str], None]
) -> list[str] | None:
    directory = top / where
    try:
        manifest = json.loads((directory / "package.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        out(f"⚠ npm outdated ({where}) skipped: no package.json to read there.")
        return None
    workspaces = isinstance(manifest, dict) and bool(manifest.get("workspaces"))
    code, stdout, stderr = run(npm_command(workspaces=workspaces), directory)
    try:
        report = json.loads(stdout or "{}") if code in (0, 1) else None
    except ValueError:
        report = None
    if not _npm_report(report):
        out(f"⚠ npm outdated ({where}) gave no answer: {(stderr or stdout).strip()[:120] or f'exit {code}'}")
        return None
    return npm_updates(report, holds, where)


def _python_lines(
    project: Path, pyproject: Mapping[str, Any], holds: Mapping[str, str], run: Runner, out: Callable[[str], None]
) -> list[str] | None:
    code, stdout, stderr = run(["uv", "pip", "list", "--outdated", "--format", "json"], project)
    try:
        report = json.loads(stdout) if code == 0 else None
    except ValueError:
        report = None
    if not isinstance(report, list) or not all(isinstance(package, dict) for package in report):
        out(f"⚠ uv pip list gave no answer: {(stderr or stdout).strip()[:120] or f'exit {code}'}")
        return None
    return python_updates(report, direct_python_dependencies(pyproject), holds)


def report_updates(
    config: DependencyCheckConfig,
    project: Path,
    top: Path,
    pyproject: Mapping[str, Any],
    *,
    run: Runner = run_command,
    out: Callable[[str], None] = print,
) -> list[str]:
    """The report half: the lines, printed under one heading — never blocking."""
    npm = config.npm if config.npm is not None else ((".",) if (top / "package.json").is_file() else ())
    answers = [_npm_lines(where, top, config.holds, run, out) for where in npm]
    answers.append(_python_lines(project, pyproject, config.holds, run, out))
    lines = [line for answer in answers if answer for line in answer]
    if lines:
        out(f"ℹ {len(lines)} minor/patch update(s) available — not blocking; take them in the next round:")
        for line in lines:
            out(f"  {line}")
    elif all(answer is not None for answer in answers):
        out("✓ Direct dependencies are current (minor/patch).")
    return lines


# --- the run ---------------------------------------------------------------------------------


#: The git variables a hook exports that pin the repository's place; dropped to discover it.
_GIT_PLACE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")


def top_level(project: Path, *, run: Runner = run_command, environ: Mapping[str, str] | None = None) -> Path:
    """The repository's top level from ``project``, or ``project`` itself outside a repo.

    git runs a hook with ``GIT_DIR`` exported (a worktree's pre-push among them), and a
    ``GIT_DIR`` without ``GIT_WORK_TREE`` makes git answer the directory it is asked in as
    the top level — a uv project in ``backend/`` then finds no ``package-lock.json`` and no
    alert counts as fixed on the branch (Kurvenschmiede's push, 0.34.2). With ``GIT_DIR``
    set and no ``GIT_WORK_TREE`` the top level is first discovered with the git place
    variables unset (``env -u``), the rule shared-workflows' commit check follows."""
    env = os.environ if environ is None else environ
    asks: list[list[str]] = []
    if env.get("GIT_DIR") and not env.get("GIT_WORK_TREE"):
        asks.append(
            ["env", *(flag for name in _GIT_PLACE for flag in ("-u", name)), "git", "rev-parse", "--show-toplevel"]
        )
    asks.append(["git", "rev-parse", "--show-toplevel"])
    for argv in asks:
        code, stdout, _ = run(argv, project)
        if code == 0 and stdout.strip():
            return Path(stdout.strip())
    return project


def check(project: Path, *, run: Runner = run_command, out: Callable[[str], None] = print) -> int:
    """The whole check from the uv project ``project``: 0 nothing blocks, 1 an open alert,
    2 the configuration cannot be read."""
    try:
        pyproject = read_pyproject(project)
        config = load_config(pyproject)
    except ConfigError as exc:
        out(f"✗ The dependency check cannot run: {exc}")
        return 2
    top = top_level(project, run=run)
    status = check_alerts(config.repo, top, run=run, out=out)
    report_updates(config, project, top, pyproject, run=run, out=out)
    return status


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m eifi1_server_kit.dependency_check [--project DIR]``. A bad flag exits 2."""
    parser = argparse.ArgumentParser(
        prog="python -m eifi1_server_kit.dependency_check",
        description="Dependabot, locally: open alerts block a push; newer minor/patch versions are a report.",
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="the uv project, its pyproject.toml's directory (default: the working one)",
    )
    args = parser.parse_args(argv)
    if os.environ.get(SKIP_VARIABLE, "") not in ("", "0"):
        print(f"Dependency check skipped ({SKIP_VARIABLE}).")
        return 0
    return check(args.project or Path.cwd())


if __name__ == "__main__":  # pragma: no cover - the command line's entry point
    raise SystemExit(main())
