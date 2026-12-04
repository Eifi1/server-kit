#!/usr/bin/env bash
# The whole gate — what CI runs, and what runs on this machine before anything is pushed.
# One script, called by both, so the local gate and CI cannot drift (keksdose's
# scripts/check-backend.sh, same idea). Every step blocks but ty's, a trial (see there).
set -euo pipefail
cd "$(dirname "$0")/.."

# `--locked`, not `--frozen`: fail when pyproject.toml and uv.lock disagree instead of
# silently installing from a stale lock.
uv sync --locked
# Known vulnerabilities in the lock — every package, the extras and the dev group — block on
# high and critical, as the ui-kit's `npm audit --audit-level=high` does; below that each
# prints one line and passes. The kit's own audit (`eifi1_server_kit.dependency_audit`, 0.21), the same
# command every backend's gate runs: `uv audit` read as JSON, each severity looked up on OSV
# (no severity anywhere counts as high), and the step fails whenever uv's report is not one
# it can read. An advisory accepted on purpose while it has no fix is one more
# `--ignore-until-fixed ID="reason"` on the line below. None today. Dependabot's open alerts
# are the kit's eifi1_server_kit.dependency_check's, before a push (.githooks/pre-push); this
# runs on every check, CI's too.
uv run --no-sync python -I -m eifi1_server_kit.dependency_audit
uv run ruff check .
uv run ruff format --check .
uv run mypy
# ty, Astral's type checker, on trial beside mypy (0.35, Marcel's call of 2026-12-04): it runs
# and prints what it finds, and does NOT fail the check, whatever it answers. mypy --strict
# above stays the gate until Marcel decides whether ty joins it or replaces it. `src` is
# clean; what it lists is the tests' (pydantic's lax inputs, which mypy's plugin takes, and
# the deliberate misuse marked for mypy alone). Its configuration is `[tool.ty]`.
uv run ty check --output-format concise || echo "ty answered $? — not part of the gate yet (a trial beside mypy)"
uv run pytest -q --cov --cov-report=term-missing
# The artefact an app installs: build it, so a packaging mistake fails here and not in an app.
rm -rf dist
uv build --quiet
# The API for the ui-kit showcase's "Server kit" group, beside the wheel: release.yml
# uploads dist/*, so every release carries the api.json the showcase pins.
uv run python scripts/export_api.py
