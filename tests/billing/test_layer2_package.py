"""Billing layer 2's modules and their extras: the ports, the service and the in-memory stores
run without FastAPI or SQLAlchemy (a CLI, a job); the router and the tables name the extra
they need."""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest


def test_the_ports_the_service_and_the_test_stores_load_no_web_framework_and_no_database() -> None:
    probe = (
        "import sys, eifi1_server_kit.billing.ports, eifi1_server_kit.billing.service,"
        " eifi1_server_kit.billing.testing;"
        "print(sorted({name.split('.')[0] for name in sys.modules} & {'fastapi', 'httpx', 'sqlalchemy'}))"
    )
    loaded = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
    assert loaded.strip() == "[]"


def test_the_billing_router_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.billing.router", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"billing\.router needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.billing.router")


def test_the_billing_tables_name_their_extra_without_sqlalchemy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.billing.sql", raising=False)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(
        ImportError,
        match=r"billing\.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit\[sql\]",
    ):
        importlib.import_module("eifi1_server_kit.billing.sql")
