"""The kit's own test session loads its PostgreSQL plugin as an app loads it
(``eifi1_server_kit.database.testing``, 0.33): the opt-in PostgreSQL tests get a database per
worker, and no test may open any other PostgreSQL database. Without ``EIFI1_TEST_POSTGRES_URL``
those tests skip, and everything else runs on SQLite as before. ``pytester`` runs the plugin's
fixtures in a session of their own (``tests/test_database_testing.py``).
"""

from __future__ import annotations

import pytest
from sqlalchemy import MetaData

import tests.billing._tables  # noqa: F401 - billing's tables join both schemas
from tests.sql_tables import Base, OtherBase

pytest_plugins = ["eifi1_server_kit.database.testing", "pytester"]


@pytest.fixture(scope="session")
def postgres_stem() -> str:
    """The kit's databases are ``eifi1_kit_…``, whatever the maintenance database is called: the
    maintenance database may be an app's, and the sweep must never read its databases as ours."""
    return "eifi1_kit"


@pytest.fixture(scope="session")
def postgres_metadata() -> MetaData:
    """Both schemas of ``tests/sql_tables.py`` in one database: the kit's table names and the
    renamed ones."""
    combined = MetaData()
    for table in (*Base.metadata.tables.values(), *OtherBase.metadata.tables.values()):
        table.to_metadata(combined)
    return combined
