"""The encrypted column types (0.34): Kurvenschmiede's three, stored as ``bytea`` or kastlan's
``text``, on SQLite through the asyncio driver (PostgreSQL in ``test_on_postgresql.py``)."""

from __future__ import annotations

import math
import warnings
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.schema import CreateTable

from eifi1_server_kit.at_rest import KeyRing, PrefixedAesGcm, derive_key, key_id_of, new_key_entry, parse_key_ring
from eifi1_server_kit.at_rest.sql import (
    EncryptedBytes,
    EncryptedColumnComparisonError,
    EncryptedJson,
    EncryptedText,
    SealedColumn,
    alembic_render_item,
    sealed_columns,
)
from tests.at_rest.test_formats import KASTLAN_INFO, ROOT, kastlan_value

RING = parse_key_ring(new_key_entry("k1"), name="GARDEN_DATA_KEYS")


def notes_table(ring: KeyRing | Any = RING, metadata: MetaData | None = None) -> Table:
    return Table(
        "notes",
        metadata or MetaData(),
        Column("id", Integer, primary_key=True),
        Column("title", EncryptedText("notes.title", 12, ring=ring)),
        Column("body", EncryptedJson("notes.body", ring=ring, stored_as="text")),
        Column("picture", EncryptedBytes("notes.picture", ring=ring)),
        Column("kind", String(20)),
    )


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'at_rest.db'}")
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_the_database_holds_ciphertext_and_python_the_values(engine: AsyncEngine) -> None:
    notes = notes_table()
    async with engine.begin() as connection:
        await connection.run_sync(notes.metadata.create_all)
        await connection.execute(
            insert(notes), [{"id": 1, "title": "Gear B7", "body": {"teeth": 42, "ratio": 1.5}, "picture": b"\x89PNG"}]
        )
        await connection.execute(insert(notes), [{"id": 2, "title": None, "body": None, "picture": None}])
        row = (await connection.execute(select(notes).where(notes.c.id == 1))).one()
        assert (row.title, row.body, row.picture) == ("Gear B7", {"teeth": 42, "ratio": 1.5}, b"\x89PNG")
        empty = (await connection.execute(select(notes).where(notes.c.title.is_(None)))).one()
        assert (empty.id, empty.title, empty.body, empty.picture) == (2, None, None, None)
        stored = (await connection.execute(text("SELECT title, body, picture FROM notes WHERE id = 1"))).one()
    assert isinstance(stored.title, bytes) and b"Gear B7" not in stored.title and key_id_of(stored.title) == "k1"
    assert isinstance(stored.body, str) and stored.body.startswith("ring:v1:k1:") and "teeth" not in stored.body
    assert RING.open(stored.picture, "notes.picture") == b"\x89PNG"


async def test_a_value_copied_into_another_column_does_not_read_there(engine: AsyncEngine) -> None:
    notes = notes_table()
    async with engine.begin() as connection:
        await connection.run_sync(notes.metadata.create_all)
        await connection.execute(insert(notes), [{"id": 1, "title": "Gear B7", "picture": b"x"}])
        await connection.execute(text("UPDATE notes SET picture = title"))
        with pytest.raises(Exception, match="does not open under the key 'k1'"):
            (await connection.execute(select(notes.c.picture))).all()


async def test_the_ring_is_read_at_every_value_and_its_legacy_values_open(engine: AsyncEngine) -> None:
    """kastlan's ``EncryptedText("bank_accounts.iban")`` on a ``text`` column: its ``enc1:``
    values read through the ring's legacy reader, every new one is the ring's."""
    rings = {"now": RING}
    iban = Table(
        "bank_accounts",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("iban", EncryptedText("bank_accounts.iban", ring=lambda: rings["now"], stored_as="text")),
    )
    async with engine.begin() as connection:
        await connection.run_sync(iban.metadata.create_all)
        await connection.execute(
            text("INSERT INTO bank_accounts (id, iban) VALUES (1, :v)"),
            {"v": kastlan_value("CH93 0076 2011 6238 5295 7", "bank_accounts.iban")},
        )
        with pytest.raises(Exception, match="no envelope GARDEN_DATA_KEYS reads"):
            (await connection.execute(select(iban.c.iban))).all()
        rings["now"] = parse_key_ring(
            new_key_entry("k1"), legacy=[PrefixedAesGcm(b"enc1:", [derive_key(ROOT, info=KASTLAN_INFO)])]
        )
        assert (await connection.execute(select(iban.c.iban))).scalar_one() == "CH93 0076 2011 6238 5295 7"
        await connection.execute(update(iban).values(iban="CH56 0483 5012 3456 7800 9"))
        stored = (await connection.execute(text("SELECT iban FROM bank_accounts"))).scalar_one()
        assert stored.startswith("ring:v1:k1:")
        assert (await connection.execute(select(iban.c.iban))).scalar_one() == "CH56 0483 5012 3456 7800 9"


def test_an_encrypted_column_refuses_to_be_compared_in_sql() -> None:
    notes = notes_table()
    for refused in (
        lambda: notes.c.title == "Gear B7",
        lambda: "B" + notes.c.title,
        lambda: notes.c.title != "x",
        lambda: notes.c.title.like("G%"),
        lambda: notes.c.title.in_(["a"]),
        lambda: notes.c.body.asc(),
        lambda: notes.c.picture > b"x",
    ):
        with pytest.raises(EncryptedColumnComparisonError, match=r"notes\.\w+ is encrypted at rest"):
            refused()
    # What the database CAN answer: whether a value is there, and the ORM's column bookkeeping.
    assert str(notes.c.title.is_(None)) == "notes.title IS NULL"
    assert str(notes.c.title == None) == "notes.title IS NULL"  # noqa: E711 - the operator under test
    assert str(notes.c.title.is_not(None)) == "notes.title IS NOT NULL"
    assert str(notes.c.title == notes.c.title) == "notes.title = notes.title"
    assert str(notes.c.kind == "x") == "notes.kind = :kind_1"


def test_the_values_are_checked_before_they_are_sealed() -> None:
    title = EncryptedText("notes.title", 3, ring=RING)
    dialect = sqlite.dialect()
    assert RING.open(title.process_bind_param("abc", dialect) or b"", "notes.title") == b"abc"
    with pytest.raises(ValueError, match=r"notes\.title holds at most 3 characters; this is 4"):
        title.process_bind_param("abcd", dialect)
    with pytest.raises(TypeError, match="holds text, not int"):
        EncryptedText("notes.title", ring=RING).process_bind_param(7, dialect)
    with pytest.raises(ValueError, match="Out of range float values are not JSON compliant"):
        EncryptedJson("notes.body", ring=RING).process_bind_param({"x": math.nan}, dialect)
    with pytest.raises(TypeError, match="holds bytes, not str"):
        EncryptedBytes("notes.picture", ring=RING).process_bind_param("x", dialect)
    picture = EncryptedBytes("notes.picture", ring=RING)
    sealed = picture.process_bind_param(memoryview(b"png"), dialect)
    assert picture.process_result_value(sealed, dialect) == b"png"
    with pytest.raises(ValueError, match="stored_as is 'bytes' or 'text', not 'json'"):
        EncryptedText("notes.title", ring=RING, stored_as="json")  # type: ignore[arg-type]


def test_the_storage_is_bytea_or_text_and_the_cache_key_names_the_column() -> None:
    bytea = EncryptedText("notes.title", ring=RING)
    as_text = EncryptedText("notes.title", ring=RING, stored_as="text")
    assert isinstance(bytea.impl, LargeBinary) and isinstance(as_text.impl, Text)
    ddl = str(CreateTable(notes_table()).compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
    assert "title BYTEA" in ddl and "body TEXT" in ddl and "picture BYTEA" in ddl
    assert bytea._static_cache_key != as_text._static_cache_key
    assert bytea._static_cache_key != EncryptedText("notes.body", ring=RING)._static_cache_key
    assert bytea._static_cache_key == EncryptedText("notes.title", ring=RING)._static_cache_key
    assert bytea._static_cache_key != EncryptedText("notes.title", ring=lambda: RING)._static_cache_key
    assert bytea._static_cache_key != EncryptedText("notes.title", 10, ring=RING)._static_cache_key
    hash(EncryptedJson("notes.body", ring=lambda: RING)._static_cache_key)


def test_every_sealed_column_is_found_with_its_context() -> None:
    metadata = MetaData()
    notes_table(metadata=metadata)
    Table("plain", metadata, Column("id", Integer, primary_key=True), Column("name", String(10)))
    Table(
        "a_first", metadata, Column("id", Integer, primary_key=True), Column("z", EncryptedText("a_first.z", ring=RING))
    )
    found = sealed_columns(metadata)
    assert [(entry.label, entry.context, entry.stored_as) for entry in found] == [
        ("a_first.z", "a_first.z", "bytes"),
        ("notes.body", "notes.body", "text"),
        ("notes.picture", "notes.picture", "bytes"),
        ("notes.title", "notes.title", "bytes"),
    ]
    assert found[0].context_for((1,)) == "a_first.z"


def test_a_foreign_key_cycle_is_walked_without_a_warning() -> None:
    # keksdose's budgets <-> users: `sorted_tables` cannot order a cycle and says so with a
    # SAWarning; the walk needs no order (the answer is sorted by name), so it raises none.
    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("budget_id", Integer, ForeignKey("budgets.id")),
        Column("totp", EncryptedText("users.totp", ring=RING)),
    )
    Table(
        "budgets",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("owner_id", Integer, ForeignKey("users.id")),
        Column("title", EncryptedText("budgets.title", ring=RING)),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        found = sealed_columns(metadata)
    assert [entry.label for entry in found] == ["budgets.title", "users.totp"]


def test_a_sealed_column_by_hand_binds_each_row_and_is_checked() -> None:
    users = Table("users", MetaData(), Column("id", Integer, primary_key=True), Column("totp_secret", String(255)))
    entry = SealedColumn(
        users, "totp_secret", context=lambda key: f"users.totp_secret:{key[0]}".encode(), stored_as="text"
    )
    assert entry.context_for((42,)) == b"users.totp_secret:42" and entry.label == "users.totp_secret"
    with pytest.raises(ValueError, match="users has no column 'secret'"):
        SealedColumn(users, "secret", context="x")
    keyless = Table("keyless", MetaData(), Column("value", LargeBinary))
    with pytest.raises(ValueError, match="keyless has no primary key"):
        SealedColumn(keyless, "value", context="x")
    with pytest.raises(ValueError, match="stored_as is 'bytes' or 'text'"):
        SealedColumn(users, "totp_secret", context="x", stored_as="json")  # type: ignore[arg-type]
    assert entry.writes == "ring"  # what a typed column's ring writes, and a hand-built one's default
    with pytest.raises(ValueError, match="writes is one of 'ring', 'secret_box', not 'enc:v1:'"):
        SealedColumn(users, "totp_secret", context="x", stored_as="text", writes="enc:v1:")  # type: ignore[arg-type]


def test_a_migration_writes_the_storage_type() -> None:
    context = SimpleNamespace(opts={"sqlalchemy_module_prefix": "sa."})
    assert alembic_render_item("type", EncryptedText("t.c", ring=RING), context) == "sa.LargeBinary()"
    assert alembic_render_item("type", EncryptedJson("t.c", ring=RING, stored_as="text"), context) == "sa.Text()"
    assert alembic_render_item("type", String(10), context) is False
    assert alembic_render_item("column", EncryptedText("t.c", ring=RING), context) is False
    bare = SimpleNamespace(opts={"sqlalchemy_module_prefix": None})
    assert alembic_render_item("type", EncryptedBytes("t.c", ring=RING), bare) == "LargeBinary()"
