"""Rotation (0.34): Kurvenschmiede's ``reencrypt`` — a page at a time, only what is stale, a write
made meanwhile kept — and the same run moving kastlan's and the seal's values onto the ring; the
status, the start-up proof and the command line. On SQLite (PostgreSQL in
``test_on_postgresql.py``)."""

from __future__ import annotations

import asyncio
import functools
import io
import itertools
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, insert, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from eifi1_server_kit.at_rest import (
    TEXT_PREFIX,
    DecryptionError,
    KeyRing,
    KeyRingError,
    PrefixedAesGcm,
    RingSeal,
    SecretBoxFormat,
    derive_key,
    key_id_of,
    new_key_entry,
    parse_key_ring,
)
from eifi1_server_kit.at_rest.rotation import (
    HELD_FOR_ROLLBACK,
    LEGACY,
    Rotation,
    Transaction,
    _stale_page,
    _write_back,
    key_status,
    rotate,
    rotation_command,
    stored_key_problems,
)
from eifi1_server_kit.at_rest.sql import EncryptedJson, EncryptedText, SealedColumn, sealed_columns
from eifi1_server_kit.auth.seal import SEALED_PREFIX, SecretBox, totp_secret_aad
from eifi1_server_kit.database import Database, DatabaseSettings, DatabaseUnreachableError
from tests.at_rest.test_formats import KASTLAN_INFO, ROOT, kastlan_value

OLD, NEW = new_key_entry("old"), new_key_entry("new")
OLD_RING = parse_key_ring(OLD, name="GARDEN_DATA_KEYS")
BOTH = parse_key_ring(f"{NEW},{OLD}", name="GARDEN_DATA_KEYS")
NEW_ONLY = parse_key_ring(NEW, name="GARDEN_DATA_KEYS")


class Rings:
    """The ring the app is on right now: what the columns read through."""

    def __init__(self) -> None:
        self.now = OLD_RING

    def __call__(self) -> KeyRing:
        return self.now


def schema(rings: Rings) -> MetaData:
    metadata = MetaData()
    Table(
        "notes",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("title", EncryptedText("notes.title", ring=rings)),
        Column("body", EncryptedJson("notes.body", ring=rings, stored_as="text")),
    )
    Table(
        "lines",
        metadata,
        Column("note_id", Integer, primary_key=True),
        Column("position", Integer, primary_key=True),
        Column("text", EncryptedText("lines.text", ring=rings)),
    )
    return metadata


def transactions(engine: AsyncEngine) -> Transaction:
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction() -> AsyncGenerator[AsyncSession]:
        async with sessions() as session, session.begin():
            yield session

    return transaction


@pytest.fixture
def rings() -> Rings:
    return Rings()


@dataclass
class World:
    engine: AsyncEngine
    metadata: MetaData

    def columns(self) -> list[SealedColumn]:
        return sealed_columns(self.metadata)

    def transaction(self) -> Transaction:
        return transactions(self.engine)


@pytest.fixture
async def world(tmp_path: Path, rings: Rings) -> AsyncIterator[World]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'rotation.db'}")
    metadata = schema(rings)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        notes, lines = metadata.tables["notes"], metadata.tables["lines"]
        await connection.execute(insert(notes), [{"id": i, "title": f"t{i}", "body": {"n": i}} for i in range(1, 6)])
        await connection.execute(insert(notes), [{"id": 6, "title": None, "body": None}])
        await connection.execute(
            insert(lines), [{"note_id": n, "position": p, "text": f"{n}.{p}"} for n in (1, 2) for p in (1, 2)]
        )
    try:
        yield World(engine, metadata)
    finally:
        await engine.dispose()


async def read_all(world: World) -> list[Any]:
    metadata = world.metadata
    async with world.engine.connect() as connection:
        notes = (await connection.execute(select(metadata.tables["notes"]).order_by(text("id")))).all()
        lines = (await connection.execute(select(metadata.tables["lines"]))).all()
    return [tuple(row) for row in (*notes, *lines)]


async def test_a_rotation_reseals_every_stale_value_a_page_at_a_time_and_then_needs_only_the_new_key(
    world: World, rings: Rings
) -> None:
    before = await read_all(world)
    rings.now = BOTH
    columns = world.columns()
    status = await key_status(world.transaction(), BOTH, columns)
    assert status == {"lines.text": Counter(old=4), "notes.body": Counter(old=5), "notes.title": Counter(old=5)}
    dry = await rotate(world.transaction(), BOTH, columns, dry_run=True)
    assert dry.moved == {"lines.text": 4, "notes.body": 5, "notes.title": 5} and dry.total_skipped == 0
    assert (await key_status(world.transaction(), BOTH, columns))["notes.title"] == Counter(old=5)

    rotation = await rotate(world.transaction(), BOTH, columns, batch=2)
    assert rotation == Rotation(moved=dry.moved, skipped={"lines.text": 0, "notes.body": 0, "notes.title": 0})
    assert rotation.total_moved == 14
    assert await key_status(world.transaction(), BOTH, columns) == {
        "lines.text": Counter(new=4),
        "notes.body": Counter(new=5),
        "notes.title": Counter(new=5),
    }
    rings.now = NEW_ONLY
    assert await read_all(world) == before
    assert (await rotate(world.transaction(), NEW_ONLY, columns)).total_moved == 0  # idempotent


async def test_a_value_the_app_changes_during_a_rotation_is_kept_as_written(world: World, rings: Rings) -> None:
    """Kurvenschmiede's third plan, F31: the write-back is a compare-and-set on the value read."""
    rings.now = BOTH
    title = next(entry for entry in world.columns() if entry.label == "notes.title")
    async with world.transaction()() as session:
        page = await _stale_page(session, title, BOTH.current, None, 10)
    assert [key for key, _ in page] == [(1,), (2,), (3,), (4,), (5,)]
    async with world.engine.begin() as connection:
        notes = title.table
        await connection.execute(notes.update().where(notes.c.id == 2).values(title="Renamed mid-rotation"))
    async with world.transaction()() as session:
        assert await _write_back(session, title, BOTH, page) == (4, 1)
    async with world.engine.connect() as connection:
        assert (
            await connection.execute(select(notes.c.title).where(notes.c.id == 2))
        ).scalar_one() == "Renamed mid-rotation"


async def test_a_value_that_does_not_open_stops_the_run_with_its_row(world: World, rings: Rings) -> None:
    async with world.engine.begin() as connection:  # another column's value, pasted over row 3's
        await connection.execute(text("UPDATE notes SET title = (SELECT text FROM lines LIMIT 1) WHERE id = 3"))
    rings.now = BOTH
    columns = [entry for entry in world.columns() if entry.label == "notes.title"]
    with pytest.raises(DecryptionError, match=r"notes\.title, row \(3,\): A value in notes\.title does not open under"):
        await rotate(world.transaction(), BOTH, columns, batch=1)
    status = (await key_status(world.transaction(), BOTH, columns))["notes.title"]
    assert status == Counter(new=2, old=3)  # the pages before it committed


async def test_the_status_names_a_key_that_left_the_ring(world: World) -> None:
    columns = world.columns()
    assert (await key_status(world.transaction(), NEW_ONLY, columns))["notes.title"] == Counter(old=5)
    problems = await stored_key_problems(world.transaction(), NEW_ONLY, columns)
    assert problems == [
        "4 value(s) in lines.text are sealed under the key 'old', not on GARDEN_DATA_KEYS",
        "5 value(s) in notes.body are sealed under the key 'old', not on GARDEN_DATA_KEYS",
        "5 value(s) in notes.title are sealed under the key 'old', not on GARDEN_DATA_KEYS",
    ]
    assert await stored_key_problems(world.transaction(), BOTH, columns) == []


async def test_the_start_up_proof_catches_a_wrong_key_under_the_right_id(world: World) -> None:
    """kastlan's ``check_data_key``: one value opened per key and column before traffic."""
    impostor = parse_key_ring(new_key_entry("old"), name="GARDEN_DATA_KEYS")
    columns = [entry for entry in world.columns() if entry.label == "notes.title"]
    assert await stored_key_problems(world.transaction(), impostor, columns) == [
        "GARDEN_DATA_KEYS does not open notes.title: A value in notes.title does not open under the key 'old': it "
        "was altered, or written into another column or row, or the key under that id is not the key it was sealed with"
    ]


async def test_a_value_deleted_after_it_was_counted_is_no_problem(world: World) -> None:
    base = world.transaction()
    calls = 0

    @asynccontextmanager
    async def deleting() -> AsyncGenerator[AsyncSession]:
        nonlocal calls
        calls += 1
        async with base() as session:
            if calls == 2:  # the status has counted; the sample's query comes next
                await session.execute(text("UPDATE notes SET title = NULL"))
            yield session

    columns = [entry for entry in world.columns() if entry.label == "notes.title"]
    assert await stored_key_problems(deleting, OLD_RING, columns) == []


async def test_kastlans_values_move_onto_the_ring_and_its_reader_comes_off(tmp_path: Path) -> None:
    """kastlan's migration: the ``enc1:`` values under its one derived key are the legacy, a
    fresh ring key the current; one run, then the reader is no longer needed."""
    reader = PrefixedAesGcm(b"enc1:", [derive_key(ROOT, info=KASTLAN_INFO)])
    ring = parse_key_ring(new_key_entry("k1"), name="KASTLAN_DATA_KEYS", legacy=[reader])
    metadata = MetaData()
    accounts = Table(
        "bank_accounts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("iban", EncryptedText("bank_accounts.iban", ring=ring, stored_as="text")),
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'kastlan.db'}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(
                text("INSERT INTO bank_accounts (id, iban) VALUES (:id, :v)"),
                [{"id": i, "v": kastlan_value(f"CH00 {i}", "bank_accounts.iban")} for i in range(1, 4)],
            )
        columns = sealed_columns(metadata)
        assert await key_status(transactions(engine), ring, columns) == {"bank_accounts.iban": Counter({LEGACY: 3})}
        assert await stored_key_problems(transactions(engine), ring, columns) == []
        assert (await rotate(transactions(engine), ring, columns)).moved == {"bank_accounts.iban": 3}
        assert await key_status(transactions(engine), ring, columns) == {"bank_accounts.iban": Counter(k1=3)}
        without_reader = parse_key_ring(new_key_entry("k0"), name="KASTLAN_DATA_KEYS")
        async with engine.connect() as connection:
            stored = (await connection.execute(text("SELECT iban FROM bank_accounts ORDER BY id"))).scalars().all()
            assert all(key_id_of(value) == "k1" for value in stored)
            assert [ring.open(value, "bank_accounts.iban") for value in stored] == [b"CH00 1", b"CH00 2", b"CH00 3"]
            assert (await connection.execute(select(accounts.c.iban).order_by(accounts.c.id))).scalars().all()[
                0
            ] == "CH00 1"
        problems = await stored_key_problems(transactions(engine), without_reader, columns)
        assert problems == ["3 value(s) in bank_accounts.iban are sealed under the key 'k1', not on KASTLAN_DATA_KEYS"]
    finally:
        await engine.dispose()


async def test_a_legacy_value_that_does_not_open_is_a_start_up_problem(tmp_path: Path) -> None:
    ring = parse_key_ring(new_key_entry("k1"), name="KASTLAN_DATA_KEYS")
    metadata = MetaData()
    Table(
        "t",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("v", EncryptedText("t.v", ring=ring, stored_as="text")),
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(text("INSERT INTO t (id, v) VALUES (1, 'stored before encryption')"))
        problems = await stored_key_problems(transactions(engine), ring, sealed_columns(metadata))
        assert problems == [
            "KASTLAN_DATA_KEYS does not open t.v: A value in t.v is in no envelope KASTLAN_DATA_KEYS reads, nor in a legacy format it was given"
        ]
    finally:
        await engine.dispose()


async def test_the_seals_totp_secrets_move_onto_the_ring_each_bound_to_its_row(tmp_path: Path) -> None:
    """keksdose's ``users.totp_secret``, sealed by the box with a per-row AAD, re-sealed by the
    ring under the same AAD: a column written out by hand with a context per row."""
    box = SecretBox("operator-key-made-up-for-this-test", label=b"keksdose.secret_box.v1")
    ring = parse_key_ring(new_key_entry("k1"), name="KEKSDOSE_DATA_KEYS", legacy=[SecretBoxFormat(box)])
    metadata = MetaData()
    users = Table("users", metadata, Column("id", Integer, primary_key=True), Column("totp_secret", String(255)))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'keksdose.db'}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(
                insert(users),
                [{"id": i, "totp_secret": box.seal(f"SECRET{i}", aad=totp_secret_aad(i))} for i in (7, 9)],
            )
            await connection.execute(insert(users), [{"id": 8, "totp_secret": None}])
        totp = SealedColumn(users, "totp_secret", context=lambda key: totp_secret_aad(key[0]), stored_as="text")
        assert (await rotate(transactions(engine), ring, [totp])).moved == {"users.totp_secret": 2}
        async with engine.connect() as connection:
            rows = (
                await connection.execute(select(users).where(users.c.totp_secret.is_not(None)).order_by(users.c.id))
            ).all()
        assert [ring.open(secret, totp_secret_aad(user_id)) for user_id, secret in rows] == [b"SECRET7", b"SECRET9"]
        assert all(secret.startswith("ring:v1:k1:") for _, secret in rows)
    finally:
        await engine.dispose()


# --- release N: a column whose seal still writes the box's enc:v1: (0.35) --------------------

KEKSDOSE_LABEL = b"keksdose.secret_box.v1"
TOTP_KEYS = "operator-key-made-up-for-this-test"


@dataclass
class Keksdose:
    """keksdose's users table with two second factors the box sealed and one account without."""

    engine: AsyncEngine
    users: Table
    ring: KeyRing

    def transaction(self) -> Transaction:
        return transactions(self.engine)

    async def secrets(self) -> list[tuple[int, str]]:
        async with self.engine.connect() as connection:
            query = select(self.users).where(self.users.c.totp_secret.is_not(None)).order_by(self.users.c.id)
            return [(user_id, secret) for user_id, secret in (await connection.execute(query)).all()]


def totp_context(key: tuple[Any, ...]) -> bytes:
    return totp_secret_aad(key[0])


@pytest.fixture
async def keksdose(tmp_path: Path) -> AsyncIterator[Keksdose]:
    box = SecretBox(TOTP_KEYS, label=KEKSDOSE_LABEL)
    ring = parse_key_ring(new_key_entry("k1"), name="KEKSDOSE_DATA_KEYS", legacy=[SecretBoxFormat(box)])
    metadata = MetaData()
    users = Table("users", metadata, Column("id", Integer, primary_key=True), Column("totp_secret", String(255)))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'keksdose.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.execute(
            insert(users), [{"id": i, "totp_secret": box.seal(f"SECRET{i}", aad=totp_secret_aad(i))} for i in (7, 9)]
        )
        await connection.execute(insert(users), [{"id": 8, "totp_secret": None}])
    yield Keksdose(engine, users, ring)
    await engine.dispose()


async def test_release_n_holds_its_totp_column_back_in_a_run_and_a_dry_run(keksdose: Keksdose) -> None:
    """The column built from the seal that still writes ``enc:v1:`` is neither re-sealed nor
    counted: every value stays one the release before opens, and the report says why."""
    seal = RingSeal(lambda: keksdose.ring, writes="secret_box")
    totp = seal.column(keksdose.users, "totp_secret", context=totp_context)
    assert (totp.writes, totp.stored_as, totp.label) == ("secret_box", "text", "users.totp_secret")
    before = await keksdose.secrets()
    for dry_run in (True, False):
        rotation = await rotate(keksdose.transaction(), keksdose.ring, [totp], dry_run=dry_run)
        assert rotation.moved == rotation.skipped == {"users.totp_secret": 0}
        assert rotation.held_back == {"users.totp_secret": HELD_FOR_ROLLBACK}
    assert await keksdose.secrets() == before
    release_before = SecretBox(TOTP_KEYS, label=KEKSDOSE_LABEL)
    assert [release_before.unseal(secret, aad=totp_secret_aad(i)) for i, secret in before] == ["SECRET7", "SECRET9"]
    # the visible sign that N+1's rotation is still due
    assert await key_status(keksdose.transaction(), keksdose.ring, [totp]) == {
        "users.totp_secret": Counter({LEGACY: 2})
    }


async def test_a_hand_built_column_that_writes_the_boxs_values_is_held_back_too(keksdose: Keksdose) -> None:
    totp = SealedColumn(keksdose.users, "totp_secret", context=totp_context, stored_as="text", writes="secret_box")
    before = await keksdose.secrets()
    rotation = await rotate(keksdose.transaction(), keksdose.ring, [totp])
    assert (rotation.total_moved, rotation.held_back) == (0, {"users.totp_secret": HELD_FOR_ROLLBACK})
    assert await keksdose.secrets() == before


async def test_flipping_the_seal_to_the_ring_rotates_the_same_column(keksdose: Keksdose) -> None:
    """Release N+1: the same construction, the seal now writing ``"ring"``, moves the box's
    values onto the ring, and each still opens through the seal."""
    seal = RingSeal(lambda: keksdose.ring)
    totp = seal.column(keksdose.users, "totp_secret", context=totp_context)
    rotation = await rotate(keksdose.transaction(), keksdose.ring, [totp])
    assert (rotation.moved, rotation.held_back) == ({"users.totp_secret": 2}, {})
    after = await keksdose.secrets()
    assert all(secret.startswith(f"{TEXT_PREFIX}k1:") for _, secret in after)
    assert [seal.unseal(secret, aad=totp_secret_aad(i)) for i, secret in after] == ["SECRET7", "SECRET9"]
    assert await key_status(keksdose.transaction(), keksdose.ring, [totp]) == {"users.totp_secret": Counter({"k1": 2})}


def test_a_page_holds_at_least_one_row() -> None:
    with pytest.raises(ValueError, match="at least one row"):
        asyncio.run(rotate(lambda: None, BOTH, [], batch=0))  # type: ignore[arg-type,return-value]


# --- the command line ---------------------------------------------------------------------


class _ExitWatch(Database):
    disposed = 0

    async def dispose(self) -> None:
        type(self).disposed += 1
        await super().dispose()


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[tuple[str, Rings]]:
    """A file database with the old ring's values, built in a loop of its own: the command runs
    its own ``asyncio.run``."""
    rings = Rings()
    url = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"

    async def seed() -> None:
        engine = create_async_engine(url)
        metadata = schema(rings)
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(insert(metadata.tables["notes"]), [{"id": i, "title": f"t{i}"} for i in (1, 2)])
        await engine.dispose()

    asyncio.run(seed())
    yield url, rings


def command(url: str, rings: Rings, *argv: str, ring: KeyRing = BOTH, out: io.StringIO | None = None) -> int:
    def current() -> KeyRing:
        rings.now = ring
        return ring

    return rotation_command(
        list(argv),
        ring=current,
        columns=lambda: sealed_columns(schema(rings)),
        database=lambda: _ExitWatch(DatabaseSettings(database_url=url), hide_parameters=False),
        variable="GARDEN_DATA_KEYS",
        hint="Run once: npm run db:setup",
        prog="python -m garden.reencrypt",
        out=out,
    )


def test_the_command_prints_a_new_key_and_touches_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    def untouched() -> Any:
        raise AssertionError("--new-key needs no ring and no database")

    assert (
        rotation_command(["--new-key", "spring"], ring=untouched, columns=untouched, database=untouched, variable="X")
        == 0
    )
    entry = capsys.readouterr().out.strip()
    assert entry.startswith("spring:") and parse_key_ring(entry).current == "spring"
    assert rotation_command(["--new-key"], ring=untouched, columns=untouched, database=untouched, variable="X") == 0
    assert capsys.readouterr().out.startswith("k20")


def test_the_help_says_rotating_takes_two_deploys_the_new_key_after_the_current_one_first(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """keksdose (0.37): the new key straight to the front lets an instance seal under a key
    another, still on the old ring, cannot open. The help says the safe order, step by step."""

    def untouched() -> Any:
        raise AssertionError("--help needs no ring and no database")

    with pytest.raises(SystemExit) as exit_:
        rotation_command(["--help"], ring=untouched, columns=untouched, database=untouched, variable="GARDEN_DATA_KEYS")
    assert exit_.value.code == 0
    printed = capsys.readouterr().out
    assert "under the current key of GARDEN_DATA_KEYS, its first" in printed
    assert "Rotating takes two deploys, never one:" in printed
    steps = [line.strip() for line in printed.splitlines() if line.lstrip()[:3] in {"1. ", "2. ", "3. "}]
    assert steps == [
        "1. add the new key (--new-key) AFTER the current one and deploy: every",
        "2. once every instance runs that, move it FIRST and deploy; then run this;",
        "3. take the old key off once --status counts none under it.",
    ]
    assert "to add AFTER the current key" in " ".join(printed.split())


def test_the_command_counts_rotates_and_disposes_of_its_database(
    seeded: tuple[str, Rings], capsys: pytest.CaptureFixture[str]
) -> None:
    url, rings = seeded
    _ExitWatch.disposed = 0
    out = io.StringIO()
    assert command(url, rings, "--status", out=out) == 0
    assert "notes.title" in out.getvalue() and "old 2" in out.getvalue() and "lines.text" in out.getvalue()
    assert "empty" in out.getvalue() and "The current key is 'new'." in out.getvalue()
    assert command(url, rings, "--dry-run") == 0
    assert "2 value(s) would be re-sealed under 'new'." in capsys.readouterr().out
    assert command(url, rings) == 0
    printed = capsys.readouterr().out
    assert "notes.title" in printed and "2 value(s) re-sealed under 'new'." in printed and "lines.text" not in printed
    assert command(url, rings) == 0
    assert "0 value(s) re-sealed" in capsys.readouterr().out
    assert _ExitWatch.disposed == 4


def test_the_command_says_when_the_app_wrote_meanwhile(
    seeded: tuple[str, Rings], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, rings = seeded

    async def busy(*args: Any, **kwargs: Any) -> Rotation:
        return Rotation(moved={"notes.title": 1}, skipped={"notes.title": 1})

    monkeypatch.setattr("eifi1_server_kit.at_rest.rotation.rotate", busy)
    assert command(url, rings) == 0
    assert "1 value(s) were changed by the app while this ran and were kept as written" in capsys.readouterr().out


def test_the_command_says_which_column_it_held_back_and_why(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An operator running release N's rotation sees the TOTP column named, untouched, beside
    the columns it re-sealed."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"
    rings = Rings()
    box = SecretBox(TOTP_KEYS, label=KEKSDOSE_LABEL)
    metadata = schema(rings)
    users = Table("users", metadata, Column("id", Integer, primary_key=True), Column("totp_secret", String(255)))

    async def seed() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(insert(metadata.tables["notes"]), [{"id": 1, "title": "t1"}])
            await connection.execute(insert(users), [{"id": 7, "totp_secret": box.seal("S", aad=totp_secret_aad(7))}])
        await engine.dispose()

    asyncio.run(seed())
    ring = parse_key_ring(f"{NEW},{OLD}", name="GARDEN_DATA_KEYS", legacy=[SecretBoxFormat(box)])
    seal = RingSeal(ring, writes="secret_box")

    def current() -> KeyRing:
        rings.now = ring
        return ring

    for argv in (["--dry-run"], []):
        assert (
            rotation_command(
                argv,
                ring=current,
                columns=lambda: [*sealed_columns(metadata), seal.column(users, "totp_secret", context=totp_context)],
                database=lambda: _ExitWatch(DatabaseSettings(database_url=url), hide_parameters=False),
                variable="GARDEN_DATA_KEYS",
            )
            == 0
        )
        printed = capsys.readouterr().out
        assert f"{'users.totp_secret':45} held back: {HELD_FOR_ROLLBACK}" in printed
        assert "notes.title" in printed and "1 value(s)" in printed

    async def stored() -> str:
        engine = create_async_engine(url)
        async with engine.connect() as connection:
            value = (await connection.execute(select(users.c.totp_secret))).scalar_one()
        await engine.dispose()
        return str(value)

    assert asyncio.run(stored()).startswith(SEALED_PREFIX)


def test_the_command_answers_1_for_what_the_operator_must_mend(
    seeded: tuple[str, Rings], capsys: pytest.CaptureFixture[str]
) -> None:
    url, rings = seeded
    assert command(url, rings, ring=NEW_ONLY) == 1  # the old key is off the ring before the run
    assert "which is not on GARDEN_DATA_KEYS" in capsys.readouterr().err

    def unset() -> KeyRing:
        return parse_key_ring("", name="GARDEN_DATA_KEYS")

    assert rotation_command([], ring=unset, columns=list, database=list, variable="GARDEN_DATA_KEYS") == 1  # type: ignore[arg-type]
    assert "GARDEN_DATA_KEYS holds no key" in capsys.readouterr().err

    class Unreachable:
        """The kit's ``Database`` as it answers a database that is not there (no driver thread
        left behind a closed loop)."""

        disposed = False

        def unit_of_work(self) -> Any:
            raise AssertionError("nothing runs without a database")

        async def ensure_reachable(self, *, hint: str = "") -> None:
            raise DatabaseUnreachableError(f"Cannot reach the database at nowhere\n{hint}")

        async def dispose(self) -> None:
            type(self).disposed = True

    assert (
        rotation_command(
            ["--status"],
            ring=lambda: BOTH,
            columns=list,
            database=Unreachable,
            hint="Run once: npm run db:setup",
            variable="X",
        )
        == 1
    )
    assert "Run once: npm run db:setup" in capsys.readouterr().err and Unreachable.disposed


def test_the_command_tells_a_ring_function_that_asks_whether_the_run_writes(
    seeded: tuple[str, Rings], capsys: pytest.CaptureFixture[str]
) -> None:
    """keksdose (0.37): its ring refuses a run that would re-seal a deployed database under the
    repository's keys, and lets ``--status`` and ``--dry-run`` look. The command tells it from
    its own reading of the flags, an abbreviation included, so keksdose's parser can go."""
    url, rings = seeded
    asked: list[bool] = []

    def ring_for_run(*, writes: bool) -> KeyRing:
        asked.append(writes)
        if writes:
            raise KeyRingError("GARDEN_DATA_KEYS holds only the repository's keys: set the deployment's ring")
        rings.now = BOTH
        return BOTH

    def run(*argv: str) -> int:
        return rotation_command(
            list(argv),
            ring=ring_for_run,
            columns=lambda: sealed_columns(schema(rings)),
            database=lambda: _ExitWatch(DatabaseSettings(database_url=url), hide_parameters=False),
            variable="GARDEN_DATA_KEYS",
        )

    assert run("--status") == 0 and run("--status", "--dry-run") == 0
    assert run("--dry-run") == 0 and run("--dry") == 0
    assert capsys.readouterr().out.count("2 value(s) would be re-sealed under 'new'.") == 2
    assert asked == [False, False, False, False]
    assert run() == 1
    assert "set the deployment's ring" in capsys.readouterr().err
    assert asked[4:] == [True]
    assert run("--new-key") == 0 and len(asked) == 5, "--new-key asks for no ring"


def test_a_ring_function_that_names_no_writes_is_called_with_nothing(
    seeded: tuple[str, Rings], capsys: pytest.CaptureFixture[str]
) -> None:
    """As before 0.37: ``writes`` goes only to a function that names it — not to one whose
    ``**kwargs`` go on elsewhere, nor to one whose signature Python cannot read (a partial over
    a builtin)."""
    url, rings = seeded
    rings.now = BOTH

    def passes_on(**options: Any) -> KeyRing:
        return parse_key_ring(f"{NEW},{OLD}", **options)

    for ring in (passes_on, functools.partial(next, itertools.repeat(BOTH))):
        assert (
            rotation_command(
                ["--dry-run"],
                ring=ring,
                columns=lambda: sealed_columns(schema(rings)),
                database=lambda: _ExitWatch(DatabaseSettings(database_url=url), hide_parameters=False),
                variable="GARDEN_DATA_KEYS",
            )
            == 0
        )
        assert "2 value(s) would be re-sealed under 'new'." in capsys.readouterr().out
