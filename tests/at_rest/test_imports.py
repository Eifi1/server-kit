"""The package's surface (0.34): every exported name real, and the ring, its setting and the
formats load without SQLAlchemy or ``cryptography`` — a settings module imports them before any
database, and an app checks its ring at start with the ``seal`` extra alone."""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module_name", ["eifi1_server_kit.at_rest", "eifi1_server_kit.at_rest.sql", "eifi1_server_kit.at_rest.rotation"]
)
def test_every_exported_name_exists(module_name: str) -> None:
    module = importlib.import_module(module_name)
    exported = module.__all__
    assert len(exported) == len(set(exported)), module_name
    for name in exported:
        assert hasattr(module, name), f"{module_name}.{name}"


def test_the_ring_and_its_setting_load_no_database_and_no_crypto() -> None:
    """A fresh interpreter, so nothing another test imported counts."""
    probe = (
        "import sys, eifi1_server_kit.at_rest;"
        "print(sorted({name.split('.')[0] for name in sys.modules} & {'cryptography', 'fastapi', 'httpx', 'sqlalchemy'}))"
    )
    loaded = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
    assert loaded.strip() == "[]"


@pytest.mark.parametrize(
    ("module_name", "missing"),
    [
        ("eifi1_server_kit.at_rest.sql", "sqlalchemy.types"),
        ("eifi1_server_kit.at_rest.rotation", "sqlalchemy.ext.asyncio"),
    ],
)
def test_the_sql_half_names_its_extra_without_sqlalchemy(
    module_name: str, missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``None`` in ``sys.modules`` makes the import fail as if the package were not installed."""
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    monkeypatch.setitem(sys.modules, missing, None)
    with pytest.raises(
        ImportError, match=r"needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit\[sql\]"
    ):
        importlib.import_module(module_name)


def test_sealing_names_its_extra_without_cryptography(monkeypatch: pytest.MonkeyPatch) -> None:
    from eifi1_server_kit.at_rest import new_key_entry, parse_key_ring

    ring = parse_key_ring(new_key_entry("k1"))
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.primitives.ciphers.aead", None)
    with pytest.raises(
        ImportError, match=r"at_rest needs cryptography: install the kit with its seal extra, eifi1-server-kit\[seal\]"
    ):
        ring.seal(b"x", "t.c")
