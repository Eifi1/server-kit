"""The local PostgreSQL an app develops and tests on, set up once: the app's role, its development
database and its tests' maintenance database. Standard library and the superuser's ``psql`` (its
package imports SQLAlchemy, which every app on PostgreSQL has).

Kurvenschmiede's, Staunlabor's and kastlan's ``scripts/setup-postgres.sh`` and keksdose's
``scripts/setup-test-pg.sh``: four copies, drifted (kastlan's re-run left ``CREATEDB`` out, only
keksdose's made an existing database the role's); one module since 0.33. Run once from the app's
uv project, with a superuser at hand::

    uv run python -m eifi1_server_kit.database.local_setup --app kurvenschmiede

**The role** (``--role``, default the app's name) gets what :mod:`eifi1_server_kit.database.testing`
needs and nothing a test could hide behind (:data:`ROLE_ATTRIBUTES`): ``LOGIN``; ``CREATEDB``, for
the plugin builds a database per worker and run beside the maintenance database and drops it,
ending only the role's own sessions first — which a role may do without any further right, so no
``WITH (FORCE)`` and no ``pg_signal_backend``; ``NOSUPERUSER NOBYPASSRLS``, so row-level security
holds for it as in production (a superuser bypasses it, and an RLS suite passes vacuously: kastlan's
and keksdose's rule).

**The databases** (``--database``, repeatable; default ``<app>`` for development and ``<app>_test``,
the maintenance database the plugin's ``postgres_maintenance_url`` names, which stays empty) are
created owned by the role, or made the role's when they exist under another owner (keksdose's
repair) — the role owns what it migrates.

**The password** is ``<APP>_DB_PASSWORD``'s (``KURVENSCHMIEDE_DB_PASSWORD``), else ``<app>_dev`` — a
laptop's, never a deployment's. A role that exists keeps its own unless the variable is set, so a
re-run never resets a password the developer chose. The URLs are printed at the end.

**The superuser** is ``sudo -u postgres psql`` (a native install, peer authentication — which is why
``psql`` does the talking: no Python driver can log in as the ``postgres`` user), or
``PG_SUPERUSER_DSN`` (``postgresql://postgres:…@127.0.0.1:5432/postgres``: Docker, a password).
Without a terminal for sudo's prompt (an agent, a CI shell) it stops before the first statement and
says what to do instead, the statements to paste included. Everything runs as one psql script on
its standard input (:func:`psql_script`; the password in no process list), and every step is
idempotent.

**Exit 0** done, **1** psql failed or there is no way to a superuser, **2** a bad flag or password.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DSN_VARIABLE",
    "ROLE_ATTRIBUTES",
    "LocalSetup",
    "Runner",
    "main",
    "paste_statements",
    "plan",
    "psql_command",
    "psql_script",
    "run_command",
    "setup",
    "urls",
]

#: A password-based superuser's URL, in place of ``sudo -u postgres``.
DSN_VARIABLE = "PG_SUPERUSER_DSN"
#: What the role is: exactly what ``database.testing`` needs, and never above row-level security.
ROLE_ATTRIBUTES = "LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB"
#: Where the printed URLs point unless ``PG_SUPERUSER_DSN`` names another server.
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5432

#: A command run from ``/``, its output the terminal's: argv and the psql script for its standard
#: input in, the exit code out; no script runs it silent (a probe) — a seam for the tests.
type Runner = Callable[[Sequence[str], str | None], int]

_APP = re.compile(r"[a-z][a-z0-9_]{0,62}")
_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_UNSAFE = re.compile(r"[\\\x00-\x1f\x7f]")


@dataclass(frozen=True)
class LocalSetup:
    """What to set up: the role, its databases and its password."""

    app: str
    role: str
    databases: tuple[str, ...]
    password: str
    #: The variable the password is read from (``KURVENSCHMIEDE_DB_PASSWORD``).
    password_variable: str
    #: Was it set? Then an existing role's password is set too; else only a new role's.
    password_given: bool


def _identifier(kind: str, pattern: re.Pattern[str]) -> Callable[[str], str]:
    def check(text: str) -> str:
        if not pattern.fullmatch(text):
            raise argparse.ArgumentTypeError(
                f"{text!r} is no {kind}: lowercase letters, digits and underscores, at most 63"
            )
        return text

    return check


def plan(
    app: str, *, role: str | None = None, databases: Sequence[str] = (), environ: Mapping[str, str] | None = None
) -> LocalSetup:
    """The setup for ``app``: ``role`` (default the app), ``databases`` (default ``<app>`` and
    ``<app>_test``) and the password from ``<APP>_DB_PASSWORD`` in ``environ`` (default the
    process's), else ``<app>_dev``. A name or password the setup could not quote safely is
    :class:`ValueError`."""
    for kind, pattern, names in (("app", _APP, [app]), ("name", _NAME, [role or app, *databases])):
        for name in names:
            if not pattern.fullmatch(name):
                raise ValueError(f"{name!r} is no {kind}: lowercase letters, digits and underscores, at most 63")
    variable = f"{app.upper()}_DB_PASSWORD"
    given = (os.environ if environ is None else environ).get(variable, "")
    password = given or f"{app}_dev"
    if _UNSAFE.search(password):
        raise ValueError(f"{variable} holds a backslash or a control character: choose another password")
    return LocalSetup(
        app=app,
        role=role or app,
        databases=tuple(dict.fromkeys(databases)) or (app, f"{app}_test"),
        password=password,
        password_variable=variable,
        password_given=bool(given),
    )


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def paste_statements(local: LocalSetup) -> list[str]:
    """The setup as plain SQL for a fresh server, to paste into a superuser's psql."""
    role = f'"{local.role}"'
    return [
        f"CREATE ROLE {role} {ROLE_ATTRIBUTES} PASSWORD {_literal(local.password)};",
        *(f'CREATE DATABASE "{database}" OWNER {role};' for database in local.databases),
    ]


def psql_script(local: LocalSetup) -> str:
    """The whole setup as one psql script, every step idempotent: the role created, or brought to
    :data:`ROLE_ATTRIBUTES` (its password only when the variable is set); each database created
    owned by the role, or made the role's."""
    role = f'"{local.role}"'
    password = f" PASSWORD {_literal(local.password)}"
    kept = f"its password from {local.password_variable}" if local.password_given else "its password kept"
    lines = [
        f"SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = {_literal(local.role)}) AS role_exists \\gset",
        "\\if :role_exists",
        f"\\echo '==> Role {local.role} exists: {ROLE_ATTRIBUTES}, {kept}'",
        f"ALTER ROLE {role} {ROLE_ATTRIBUTES}{password if local.password_given else ''};",
        "\\else",
        f"\\echo '==> Creating role {local.role}: {ROLE_ATTRIBUTES}'",
        f"CREATE ROLE {role} {ROLE_ATTRIBUTES}{password};",
        "\\endif",
    ]
    for database in local.databases:
        lines += [
            f"SELECT EXISTS (SELECT FROM pg_database WHERE datname = {_literal(database)}) AS database_exists \\gset",
            "\\if :database_exists",
            f"\\echo '==> Database {database} exists; owned by {local.role}'",
            f'ALTER DATABASE "{database}" OWNER TO {role};',
            "\\else",
            f"\\echo '==> Creating database {database}, owned by {local.role}'",
            f'CREATE DATABASE "{database}" OWNER {role};',
            "\\endif",
        ]
    return "\n".join(lines) + "\n"


def psql_command(dsn: str | None) -> list[str]:
    """The superuser's psql: ``PG_SUPERUSER_DSN``'s, else the ``postgres`` user's through sudo.
    No ``.psqlrc``, no command tags, the first error ends the script."""
    options = ["-X", "-q", "-v", "ON_ERROR_STOP=1"]
    if dsn:
        return ["psql", *options, f"--dbname={dsn}"]
    return ["sudo", "-u", "postgres", "psql", *options, "--dbname=postgres"]


def urls(local: LocalSetup, dsn: str | None = None) -> list[str]:
    """Each database's URL for the app's settings (``postgresql+asyncpg``), on the DSN's server
    when it names one, else :data:`DEFAULT_HOST`:5432."""
    host, port = DEFAULT_HOST, DEFAULT_PORT
    if dsn:
        try:
            parts = urlsplit(dsn)
            if parts.scheme in ("postgresql", "postgres"):
                host, port = parts.hostname or host, parts.port or port
        except ValueError:
            pass  # a key=value DSN, or no port to read: the defaults
    server = f"[{host}]" if ":" in host else host
    password = quote(local.password, safe="")
    return [f"postgresql+asyncpg://{local.role}:{password}@{server}:{port}/{database}" for database in local.databases]


def _advice(local: LocalSetup) -> str:
    statements = "\n".join(f"       {statement}" for statement in paste_statements(local))
    return (
        "This needs a PostgreSQL superuser to create the role, and sudo has no terminal to ask for a\n"
        "password on. Any one of these:\n\n"
        "  1. Run it from an interactive terminal.\n\n"
        "  2. Point it at a password-based superuser instead of sudo, before the same command:\n"
        f'       {DSN_VARIABLE}="postgresql://postgres:PASSWORD@127.0.0.1:5432/postgres"\n\n'
        "  3. Paste this into a superuser's psql yourself; on a fresh server it is the whole setup:\n"
        f"{statements}"
    )


def run_command(argv: Sequence[str], script: str | None) -> int:
    """Run ``argv`` from ``/`` (the ``postgres`` user may not enter the caller's directory, and psql
    would warn so on every call: keksdose's finding), ``script`` its standard input and its output
    the terminal's; with no script, silent. A missing program is exit 127, as a shell says."""
    quiet = script is None
    try:
        return subprocess.run(
            list(argv),
            input=script,
            text=True,
            cwd="/",
            stdin=subprocess.DEVNULL if quiet else None,
            stdout=subprocess.DEVNULL if quiet else None,
            stderr=subprocess.DEVNULL if quiet else None,
            check=False,
        ).returncode
    except FileNotFoundError:
        if not quiet:
            print(f"✗ {argv[0]} is not installed", file=sys.stderr)
        return 127


def setup(
    local: LocalSetup,
    *,
    dsn: str | None = None,
    interactive: bool = True,
    run: Runner = run_command,
    out: Callable[[str], None] = print,
) -> int:
    """Set it up: 0 done, 1 psql failed or there is no way to a superuser — sudo with neither
    cached credentials nor a terminal to ask on, said before anything ran."""
    if not dsn and not interactive and run(["sudo", "-n", "true"], None) != 0:
        out(_advice(local))
        return 1
    code = run(psql_command(dsn), psql_script(local))
    if code != 0:
        out(f"✗ The setup stopped: psql exited {code}; every step before the failing one stands, and a re-run is safe.")
        return 1
    if local.password_given:
        out(f"Done. The databases' URLs, with {local.password_variable}'s password:")
    else:
        out(
            f"Done. The databases' URLs, with the password of a role created now ({local.password_variable} "
            "sets another; a role that already existed kept its own):"
        )
    for url in urls(local, dsn):
        out(f"  {url}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m eifi1_server_kit.database.local_setup --app NAME [--role NAME] [--database NAME]…``."""
    parser = argparse.ArgumentParser(
        prog="python -m eifi1_server_kit.database.local_setup",
        description="Set up the local PostgreSQL once: the app's role, its development and test databases.",
    )
    parser.add_argument("--app", required=True, type=_identifier("app", _APP), help="the app's name: kurvenschmiede")
    parser.add_argument("--role", type=_identifier("role", _NAME), help="the role (default: the app's name)")
    parser.add_argument(
        "--database",
        action="append",
        default=[],
        type=_identifier("database", _NAME),
        help="a database the role owns (repeatable; default: <app> and <app>_test)",
    )
    args = parser.parse_args(argv)
    try:
        local = plan(args.app, role=args.role, databases=args.database)
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    stdin = sys.stdin
    return setup(local, dsn=os.environ.get(DSN_VARIABLE), interactive=stdin is not None and stdin.isatty())


if __name__ == "__main__":  # pragma: no cover - the command line's entry point
    raise SystemExit(main())
