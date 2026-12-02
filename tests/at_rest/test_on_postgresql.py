"""Encryption at rest on a real PostgreSQL (0.34), opt-in as the kit's other ``sql`` suites:
``bytea`` and ``text`` columns through asyncpg, the stale filter's ``substr`` on both, the
compare-and-set write-back, a composite primary key's paging, and kastlan's and the seal's values
moved onto the ring — what SQLite takes the same statements for, but not the same types::

    EIFI1_TEST_POSTGRES_URL=postgresql+asyncpg://user:password@127.0.0.1:5432/maintenance \\
        uv run pytest tests/at_rest/test_on_postgresql.py

A database of the test's own (the plugin's ``postgres_empty_database``), dropped after it.
Without the variable the tests skip (``EIFI1_REQUIRE_POSTGRES=1`` fails them).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, insert, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from eifi1_server_kit.at_rest import (
    PrefixedAesGcm,
    SecretBoxFormat,
    derive_key,
    key_id_of,
    new_key_entry,
    parse_key_ring,
)
from eifi1_server_kit.at_rest.rotation import LEGACY, _stale_page, _write_back, key_status, rotate, stored_key_problems
from eifi1_server_kit.at_rest.sql import (
    EncryptedBytes,
    EncryptedColumnComparisonError,
    EncryptedJson,
    EncryptedText,
    SealedColumn,
    sealed_columns,
)
from eifi1_server_kit.auth.seal import SecretBox, totp_secret_aad
from tests.at_rest.test_formats import KASTLAN_INFO, ROOT, kastlan_value
from tests.at_rest.test_rotation import BOTH, NEW_ONLY, Rings, transactions


@pytest.fixture
async def engine(postgres_empty_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(postgres_empty_database)
    try:
        yield engine
    finally:
        await engine.dispose()


def schema(rings: Rings) -> MetaData:
    metadata = MetaData()
    Table(
        "garden_notes",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("title", EncryptedText("garden_notes.title", 12, ring=rings)),
        Column("body", EncryptedJson("garden_notes.body", ring=rings, stored_as="text")),
        Column("picture", EncryptedBytes("garden_notes.picture", ring=rings)),
    )
    Table(
        "garden_lines",
        metadata,
        Column("note_id", Integer, primary_key=True),
        Column("position", Integer, primary_key=True),
        Column("text", EncryptedText("garden_lines.text", ring=rings, stored_as="text")),
    )
    return metadata


async def test_the_columns_hold_ciphertext_and_a_rotation_moves_them_on_postgresql(engine: AsyncEngine) -> None:
    rings = Rings()
    metadata = schema(rings)
    notes, lines = metadata.tables["garden_notes"], metadata.tables["garden_lines"]
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.execute(
            insert(notes), [{"id": i, "title": f"t{i}", "body": {"n": i}, "picture": bytes([i])} for i in range(1, 6)]
        )
        await connection.execute(insert(notes), [{"id": 6, "title": None, "body": None, "picture": None}])
        await connection.execute(
            insert(lines), [{"note_id": n, "position": p, "text": f"{n}.{p}"} for n in (1, 2, 3) for p in (2, 1)]
        )
        kinds: dict[str, str] = dict(
            (
                await connection.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'garden_notes'"
                    )
                )
            ).all()
        )
        assert kinds["title"] == "bytea" and kinds["body"] == "text" and kinds["picture"] == "bytea"
        stored = (await connection.execute(text("SELECT title, body FROM garden_notes WHERE id = 1"))).one()
        assert key_id_of(stored.title) == "old" and b"t1" not in stored.title and stored.body.startswith("ring:v1:old:")
        row = (await connection.execute(select(notes).where(notes.c.id == 1))).one()
        assert (row.title, row.body, row.picture) == ("t1", {"n": 1}, b"\x01")
        assert (await connection.execute(select(notes.c.id).where(notes.c.title.is_(None)))).scalar_one() == 6
    with pytest.raises(EncryptedColumnComparisonError):
        select(notes).where(notes.c.title == "t1")

    rings.now = BOTH
    columns = sealed_columns(metadata)
    status = await key_status(transactions(engine), BOTH, columns)
    assert status == {
        "garden_lines.text": Counter(old=6),
        "garden_notes.body": Counter(old=5),
        "garden_notes.picture": Counter(old=5),
        "garden_notes.title": Counter(old=5),
    }
    assert (await rotate(transactions(engine), BOTH, columns, dry_run=True)).total_moved == 21

    title = next(entry for entry in columns if entry.label == "garden_notes.title")
    async with transactions(engine)() as session:
        page = await _stale_page(session, title, BOTH.current, None, 2)
    async with engine.begin() as connection:
        await connection.execute(notes.update().where(notes.c.id == 1).values(title="Renamed"))
    async with transactions(engine)() as session:
        assert await _write_back(session, title, BOTH, page) == (1, 1)

    rotation = await rotate(transactions(engine), BOTH, columns, batch=2)
    assert rotation.moved == {
        "garden_lines.text": 6,
        "garden_notes.body": 5,
        "garden_notes.picture": 5,
        "garden_notes.title": 3,
    }
    assert await stored_key_problems(transactions(engine), NEW_ONLY, columns) == []
    rings.now = NEW_ONLY
    async with engine.connect() as connection:
        rows = (await connection.execute(select(notes).order_by(notes.c.id))).all()
        assert [row.title for row in rows] == ["Renamed", "t2", "t3", "t4", "t5", None]
        assert sorted((await connection.execute(select(lines.c.text))).scalars().all()) == [
            "1.1",
            "1.2",
            "2.1",
            "2.2",
            "3.1",
            "3.2",
        ]
    assert {kid for counts in (await key_status(transactions(engine), BOTH, columns)).values() for kid in counts} == {
        "new"
    }


async def test_kastlans_and_the_seals_values_move_onto_the_ring_on_postgresql(engine: AsyncEngine) -> None:
    box = SecretBox("operator-key-made-up-for-this-test", label=b"keksdose.secret_box.v1")
    ring = parse_key_ring(
        new_key_entry("k1"),
        name="APP_DATA_KEYS",
        legacy=[PrefixedAesGcm(b"enc1:", [derive_key(ROOT, info=KASTLAN_INFO)]), SecretBoxFormat(box)],
    )
    metadata = MetaData()
    accounts = Table(
        "bank_accounts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("iban", EncryptedText("bank_accounts.iban", ring=ring, stored_as="text")),
    )
    users = Table("users", metadata, Column("id", Integer, primary_key=True), Column("totp_secret", String(255)))
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.execute(
            text("INSERT INTO bank_accounts (id, iban) VALUES (:id, :v)"),
            [{"id": i, "v": kastlan_value(f"CH00 {i}", "bank_accounts.iban")} for i in (1, 2)],
        )
        await connection.execute(
            insert(users), [{"id": i, "totp_secret": box.seal(f"S{i}", aad=totp_secret_aad(i))} for i in (7, 8)]
        )
    columns = [
        *sealed_columns(metadata),
        SealedColumn(users, "totp_secret", context=lambda key: totp_secret_aad(key[0]), stored_as="text"),
    ]
    assert await key_status(transactions(engine), ring, columns) == {
        "bank_accounts.iban": Counter({LEGACY: 2}),
        "users.totp_secret": Counter({LEGACY: 2}),
    }
    assert await stored_key_problems(transactions(engine), ring, columns) == []
    assert (await rotate(transactions(engine), ring, columns)).total_moved == 4
    async with engine.connect() as connection:
        assert (await connection.execute(select(accounts.c.iban).order_by(accounts.c.id))).scalars().all() == [
            "CH00 1",
            "CH00 2",
        ]
        secrets = (await connection.execute(select(users).order_by(users.c.id))).all()
    assert [ring.open(secret, totp_secret_aad(user_id)) for user_id, secret in secrets] == [b"S7", b"S8"]
    assert await key_status(transactions(engine), ring, columns) == {
        "bank_accounts.iban": Counter(k1=2),
        "users.totp_secret": Counter(k1=2),
    }
