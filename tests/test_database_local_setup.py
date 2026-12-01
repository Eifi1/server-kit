"""The local PostgreSQL's one-time setup (``eifi1_server_kit.database.local_setup``, 0.33): the role
``database.testing`` needs, the development and maintenance databases, one idempotent psql script
on standard input, and the advice when sudo has no terminal. The script's control flow was checked
by hand on psql 14 (``\\gset``, ``\\if``, both branches); here it is pinned as text."""

from __future__ import annotations

import io
import subprocess
from collections.abc import Sequence
from typing import Any

import pytest

from eifi1_server_kit.database import local_setup as kit_setup


class Calls:
    """The runner: each call recorded, each answered by its program's exit code."""

    def __init__(self, **codes: int) -> None:
        self.codes = codes
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, argv: Sequence[str], script: str | None) -> int:
        self.calls.append((list(argv), script))
        return self.codes.get(argv[0], 0)


def _local(**environ: str) -> kit_setup.LocalSetup:
    return kit_setup.plan("staunlabor", environ=environ)


# --- the plan --------------------------------------------------------------------------------


def test_the_app_names_the_role_its_databases_and_its_password() -> None:
    assert kit_setup.plan("kurvenschmiede", environ={}) == kit_setup.LocalSetup(
        app="kurvenschmiede",
        role="kurvenschmiede",
        databases=("kurvenschmiede", "kurvenschmiede_test"),
        password="kurvenschmiede_dev",
        password_variable="KURVENSCHMIEDE_DB_PASSWORD",
        password_given=False,
    )


def test_a_role_databases_and_a_password_of_the_apps_own() -> None:
    """keksdose's shape: a test role of its own, the maintenance database alone, its password."""
    local = kit_setup.plan(
        "keksdose",
        role="keksdose_test",
        databases=["keksdose_test", "keksdose_test"],
        environ={"KEKSDOSE_DB_PASSWORD": "keksdose_test"},
    )
    assert (local.role, local.databases, local.password, local.password_given) == (
        "keksdose_test",
        ("keksdose_test",),
        "keksdose_test",
        True,
    )


def test_the_password_is_read_from_the_processs_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASTLAN_DB_PASSWORD", "chosen")
    assert kit_setup.plan("kastlan").password == "chosen"
    monkeypatch.setenv("KASTLAN_DB_PASSWORD", "")
    assert kit_setup.plan("kastlan").password == "kastlan_dev", "an empty variable is no password"


@pytest.mark.parametrize(
    ("app", "role", "databases", "said"),
    [
        ("Kastlan", None, (), "'Kastlan' is no app"),
        ("1app", None, (), "'1app' is no app"),
        ("kastlan", "kastlan-dev", (), "'kastlan-dev' is no name"),
        ("kastlan", None, ('kastlan"; DROP DATABASE x; --',), "is no name"),
        ("kastlan", None, ("k" * 64,), "is no name"),
        ("kastlan", None, ("kastlan_test\n",), "is no name"),
    ],
)
def test_a_name_the_setup_could_not_quote_safely_is_refused(
    app: str, role: str | None, databases: tuple[str, ...], said: str
) -> None:
    with pytest.raises(ValueError, match=said):
        kit_setup.plan(app, role=role, databases=databases, environ={})


@pytest.mark.parametrize("password", ["back\\slash", "new\nline", "nul\x00"])
def test_a_password_the_setup_could_not_quote_safely_is_refused(password: str) -> None:
    with pytest.raises(ValueError, match="KASTLAN_DB_PASSWORD holds a backslash or a control character"):
        kit_setup.plan("kastlan", environ={"KASTLAN_DB_PASSWORD": password})


# --- the statements ----------------------------------------------------------------------------


def test_the_script_creates_or_brings_the_role_and_each_database_to_shape() -> None:
    assert kit_setup.psql_script(_local()) == (
        "SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = 'staunlabor') AS role_exists \\gset\n"
        "\\if :role_exists\n"
        "\\echo '==> Role staunlabor exists: LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB, its password kept'\n"
        'ALTER ROLE "staunlabor" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB;\n'
        "\\else\n"
        "\\echo '==> Creating role staunlabor: LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB'\n"
        "CREATE ROLE \"staunlabor\" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB PASSWORD 'staunlabor_dev';\n"
        "\\endif\n"
        "SELECT EXISTS (SELECT FROM pg_database WHERE datname = 'staunlabor') AS database_exists \\gset\n"
        "\\if :database_exists\n"
        "\\echo '==> Database staunlabor exists; owned by staunlabor'\n"
        'ALTER DATABASE "staunlabor" OWNER TO "staunlabor";\n'
        "\\else\n"
        "\\echo '==> Creating database staunlabor, owned by staunlabor'\n"
        'CREATE DATABASE "staunlabor" OWNER "staunlabor";\n'
        "\\endif\n"
        "SELECT EXISTS (SELECT FROM pg_database WHERE datname = 'staunlabor_test') AS database_exists \\gset\n"
        "\\if :database_exists\n"
        "\\echo '==> Database staunlabor_test exists; owned by staunlabor'\n"
        'ALTER DATABASE "staunlabor_test" OWNER TO "staunlabor";\n'
        "\\else\n"
        "\\echo '==> Creating database staunlabor_test, owned by staunlabor'\n"
        'CREATE DATABASE "staunlabor_test" OWNER "staunlabor";\n'
        "\\endif\n"
    )


def test_a_password_from_the_variable_is_set_on_an_existing_role_too() -> None:
    script = kit_setup.psql_script(_local(STAUNLABOR_DB_PASSWORD="it's mine"))
    assert "\\echo '==> Role staunlabor exists: LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB, its password from " \
           "STAUNLABOR_DB_PASSWORD'\n" in script  # fmt: skip
    assert "ALTER ROLE \"staunlabor\" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB PASSWORD 'it''s mine';\n" in script
    assert "CREATE ROLE \"staunlabor\" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB PASSWORD 'it''s mine';\n" in script
    assert "it's mine" not in script.replace("it''s mine", ""), "the quote is doubled everywhere"


def test_the_statements_to_paste_are_the_fresh_servers_setup() -> None:
    assert kit_setup.paste_statements(_local()) == [
        "CREATE ROLE \"staunlabor\" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB PASSWORD 'staunlabor_dev';",
        'CREATE DATABASE "staunlabor" OWNER "staunlabor";',
        'CREATE DATABASE "staunlabor_test" OWNER "staunlabor";',
    ]


def test_the_superusers_psql_is_the_dsns_or_the_postgres_users() -> None:
    options = ["-X", "-q", "-v", "ON_ERROR_STOP=1"]
    assert kit_setup.psql_command(None) == ["sudo", "-u", "postgres", "psql", *options, "--dbname=postgres"]
    dsn = "postgresql://postgres:secret@127.0.0.1:5433/postgres"
    assert kit_setup.psql_command(dsn) == ["psql", *options, f"--dbname={dsn}"]


@pytest.mark.parametrize(
    ("dsn", "server"),
    [
        (None, "127.0.0.1:5432"),
        ("postgresql://postgres:postgres@db.internal:5433/postgres", "db.internal:5433"),
        ("postgres://postgres@localhost/postgres", "localhost:5432"),
        ("postgresql:///postgres?host=/var/run/postgresql", "127.0.0.1:5432"),
        ("postgresql://postgres@[::1]:5434/postgres", "[::1]:5434"),
        ("postgresql://postgres@db:99999/postgres", "127.0.0.1:5432"),
        ("host=db.internal port=5433 user=postgres", "127.0.0.1:5432"),
    ],
)
def test_the_urls_name_the_dsns_server(dsn: str | None, server: str) -> None:
    assert kit_setup.urls(_local(), dsn) == [
        f"postgresql+asyncpg://staunlabor:staunlabor_dev@{server}/staunlabor",
        f"postgresql+asyncpg://staunlabor:staunlabor_dev@{server}/staunlabor_test",
    ]


def test_a_password_is_quoted_in_the_urls() -> None:
    local = _local(STAUNLABOR_DB_PASSWORD="p@ss:w/rd")
    assert kit_setup.urls(local)[0] == "postgresql+asyncpg://staunlabor:p%40ss%3Aw%2Frd@127.0.0.1:5432/staunlabor"


# --- the run -----------------------------------------------------------------------------------


def test_the_setup_runs_one_script_and_prints_the_urls() -> None:
    calls = Calls()
    lines: list[str] = []
    assert kit_setup.setup(_local(), run=calls, out=lines.append) == 0
    assert calls.calls == [(kit_setup.psql_command(None), kit_setup.psql_script(_local()))]
    assert lines == [
        "Done. The databases' URLs, with the password of a role created now (STAUNLABOR_DB_PASSWORD sets another; "
        "a role that already existed kept its own):",
        "  postgresql+asyncpg://staunlabor:staunlabor_dev@127.0.0.1:5432/staunlabor",
        "  postgresql+asyncpg://staunlabor:staunlabor_dev@127.0.0.1:5432/staunlabor_test",
    ]


def test_a_dsn_needs_no_sudo_and_names_the_server() -> None:
    dsn = "postgresql://postgres:postgres@127.0.0.1:5433/postgres"
    local = _local(STAUNLABOR_DB_PASSWORD="chosen")
    calls = Calls()
    lines: list[str] = []
    assert kit_setup.setup(local, dsn=dsn, interactive=False, run=calls, out=lines.append) == 0
    assert [argv[0] for argv, _script in calls.calls] == ["psql"], "no sudo probe"
    assert lines[0] == "Done. The databases' URLs, with STAUNLABOR_DB_PASSWORD's password:"
    assert lines[1] == "  postgresql+asyncpg://staunlabor:chosen@127.0.0.1:5433/staunlabor"


def test_without_a_terminal_for_sudo_it_stops_before_anything_ran() -> None:
    calls = Calls(sudo=1)
    lines: list[str] = []
    assert kit_setup.setup(_local(), interactive=False, run=calls, out=lines.append) == 1
    assert calls.calls == [(["sudo", "-n", "true"], None)], "the probe alone, silent"
    advice = lines[0]
    assert "sudo has no terminal to ask for a\npassword on" in advice
    assert 'PG_SUPERUSER_DSN="postgresql://postgres:PASSWORD@127.0.0.1:5432/postgres"' in advice
    assert advice.endswith(
        "       CREATE ROLE \"staunlabor\" LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB PASSWORD 'staunlabor_dev';\n"
        '       CREATE DATABASE "staunlabor" OWNER "staunlabor";\n'
        '       CREATE DATABASE "staunlabor_test" OWNER "staunlabor";'
    )


def test_sudo_with_cached_credentials_needs_no_terminal() -> None:
    calls = Calls()
    assert kit_setup.setup(_local(), interactive=False, run=calls, out=lambda _line: None) == 0
    assert [argv[:2] for argv, _script in calls.calls] == [["sudo", "-n"], ["sudo", "-u"]]


def test_a_failing_psql_fails_the_setup() -> None:
    lines: list[str] = []
    assert kit_setup.setup(_local(), run=Calls(sudo=3), out=lines.append) == 1
    assert lines == [
        "✗ The setup stopped: psql exited 3; every step before the failing one stands, and a re-run is safe."
    ]


def test_a_script_runs_from_the_root_on_psqls_standard_input(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append({"argv": argv, **kwargs})
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert kit_setup.run_command(("psql", "-X"), "SELECT 1;\n") == 0
    assert seen[0] == {
        "argv": ["psql", "-X"],
        "input": "SELECT 1;\n",
        "text": True,
        "cwd": "/",
        "stdin": None,
        "stdout": None,
        "stderr": None,
        "check": False,
    }
    assert kit_setup.run_command(["sudo", "-n", "true"], None) == 0
    assert seen[1]["input"] is None
    assert seen[1]["stdin"] is seen[1]["stdout"] is seen[1]["stderr"] is subprocess.DEVNULL, "a probe is silent"


def test_a_missing_program_is_exit_127(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(subprocess, "run", run)
    assert kit_setup.run_command(["sudo", "-n", "true"], None) == 127
    assert capsys.readouterr().err == "", "a probe stays silent"
    assert kit_setup.run_command(["psql"], "SELECT 1;\n") == 127
    assert capsys.readouterr().err == "✗ psql is not installed\n"


# --- the command line --------------------------------------------------------------------------


@pytest.fixture
def setups(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    def fake_setup(local: kit_setup.LocalSetup, **kwargs: Any) -> int:
        seen.append({"local": local, **kwargs})
        return 0

    monkeypatch.setattr(kit_setup, "setup", fake_setup)
    monkeypatch.delenv(kit_setup.DSN_VARIABLE, raising=False)
    monkeypatch.delenv("KASTLAN_DB_PASSWORD", raising=False)
    return seen


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_the_command_line_plans_and_sets_up(monkeypatch: pytest.MonkeyPatch, setups: list[dict[str, Any]]) -> None:
    monkeypatch.setattr("sys.stdin", _Terminal())
    argv = ["--app", "kastlan", "--database", "kastlan", "--database", "kastlan_test", "--database", "kastlan_rls_test"]
    assert kit_setup.main(argv) == 0
    assert setups == [
        {
            "local": kit_setup.plan("kastlan", databases=["kastlan", "kastlan_test", "kastlan_rls_test"], environ={}),
            "dsn": None,
            "interactive": True,
        }
    ]


def test_without_a_terminal_or_with_a_dsn(monkeypatch: pytest.MonkeyPatch, setups: list[dict[str, Any]]) -> None:
    monkeypatch.setenv(kit_setup.DSN_VARIABLE, "postgresql://postgres:postgres@127.0.0.1:5432/postgres")
    monkeypatch.setattr("sys.stdin", io.StringIO())
    assert kit_setup.main(["--app", "kastlan", "--role", "kastlan_owner"]) == 0
    monkeypatch.setattr("sys.stdin", None)
    assert kit_setup.main(["--app", "kastlan"]) == 0
    assert [(seen["local"].role, seen["dsn"][:13], seen["interactive"]) for seen in setups] == [
        ("kastlan_owner", "postgresql://", False),
        ("kastlan", "postgresql://", False),
    ]


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        ([], "the following arguments are required: --app"),
        (["--app", "Kastlan"], "'Kastlan' is no app"),
        (["--app", "kastlan", "--role", "kastlan-dev"], "'kastlan-dev' is no role"),
        (["--app", "kastlan", "--database", "kastlan test"], "'kastlan test' is no database"),
    ],
)
def test_a_bad_flag_is_a_broken_call(
    argv: list[str], said: str, setups: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        kit_setup.main(argv)
    assert stopped.value.code == 2
    assert said in capsys.readouterr().err
    assert setups == []


def test_a_bad_password_is_a_broken_call(
    monkeypatch: pytest.MonkeyPatch, setups: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KASTLAN_DB_PASSWORD", "back\\slash")
    assert kit_setup.main(["--app", "kastlan"]) == 2
    assert (
        capsys.readouterr().err
        == "✗ KASTLAN_DB_PASSWORD holds a backslash or a control character: choose another password\n"
    )
    assert setups == []
