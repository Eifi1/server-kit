"""The key ring (0.34): Kurvenschmiede's envelope, its ids and its loud failures — without a
database. Every key here is made in the test (``generate_key``) or is an obvious pattern."""

from __future__ import annotations

import base64
import os
from datetime import date

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from eifi1_server_kit.at_rest import (
    DEFAULT_DIGEST_LABEL,
    ENVELOPE_VERSION,
    KEY_BYTES,
    TEXT_PREFIX,
    DecryptionError,
    KeyRing,
    KeyRingError,
    generate_key,
    key_id_of,
    new_key_entry,
    parse_key_ring,
    resolve_ring,
)

PATTERN_KEY = base64.b64encode(b"o" * 32).decode()  # Kurvenschmiede's own test pattern


def ring_of(*kids: str) -> KeyRing:
    return parse_key_ring(",".join(f"{kid}:{generate_key()}" for kid in kids), name="APP_DATA_KEYS")


def test_a_value_opens_under_the_ring_that_sealed_it_in_either_form() -> None:
    ring = ring_of("k1")
    sealed = ring.seal(b"Gear B7", "gears.title")
    text = ring.seal_text(b"Gear B7", "gears.title")
    assert b"Gear B7" not in sealed and "Gear B7" not in text
    assert sealed[0] == ENVELOPE_VERSION and sealed[1:4] == b"\x02k1"
    assert text.startswith(f"{TEXT_PREFIX}k1:")
    assert ring.open(sealed, "gears.title") == ring.open(text, b"gears.title") == b"Gear B7"
    assert ring.open(memoryview(sealed), "gears.title") == ring.open(bytearray(sealed), "gears.title") == b"Gear B7"
    assert ring.seal(b"Gear B7", "gears.title") != sealed  # a fresh nonce every time


def test_the_two_forms_hold_one_envelope_so_one_turns_into_the_other_without_a_key() -> None:
    ring = ring_of("k1")
    sealed = ring.seal(b"x", "t.c")
    header = sealed[:4]
    text = f"{TEXT_PREFIX}k1:" + base64.urlsafe_b64encode(sealed[len(header) :]).decode()
    assert ring.open(text, "t.c") == b"x"


def test_the_first_key_seals_and_every_key_opens() -> None:
    old_entry, new_entry = new_key_entry("old"), new_key_entry("new")
    old = parse_key_ring(old_entry)
    rotated = parse_key_ring(f"{new_entry},\n  {old_entry}\n")
    by_old = old.seal(b"x", "t.c")
    assert rotated.current == "new" and rotated.key_ids == ("new", "old")
    assert rotated.open(by_old, "t.c") == b"x"
    by_new = rotated.seal(b"x", "t.c")
    assert key_id_of(by_new) == "new" and rotated.is_current(by_new) and not rotated.is_current(by_old)
    assert parse_key_ring(new_entry).open(by_new, "t.c") == b"x"


def test_a_key_that_left_the_ring_is_named_with_the_ring() -> None:
    sealed = ring_of("gone").seal(b"x", "projects.name")
    with pytest.raises(
        DecryptionError, match=r"under the key 'gone', which is not on APP_DATA_KEYS \(it holds k2, k1\)"
    ):
        ring_of("k2", "k1").open(sealed, "projects.name")


def test_a_flipped_byte_a_moved_value_and_a_relabelled_id_fail_loudly() -> None:
    ring = ring_of("k1")
    sealed = ring.seal(b"x", "projects.name")
    flipped = sealed[:-1] + bytes([sealed[-1] ^ 1])
    for value, context in ((flipped, "projects.name"), (sealed, "projects.description")):
        with pytest.raises(DecryptionError, match="does not open under the key 'k1'"):
            ring.open(value, context)
    twin = parse_key_ring(f"k1:{generate_key()}")  # the right id, another key
    with pytest.raises(DecryptionError, match="not the key it was sealed with"):
        twin.open(sealed, "projects.name")
    # The same key under two ids: a value relabelled from one to the other does not open, the id
    # being in the associated data.
    key = generate_key()
    two = parse_key_ring(f"a:{key}")
    relabelled = parse_key_ring(f"b:{generate_key()},a:{key}")
    moved = b"\x01\x01b" + two.seal(b"x", "t.c")[3:]
    with pytest.raises(DecryptionError, match="'b'"):
        relabelled.open(moved, "t.c")


@pytest.mark.parametrize(
    ("stored", "message"),
    [
        (b"\x01", "no readable key id"),
        (b"\x01\x05ab", "no readable key id"),
        (b"\x01\x02\xff\xfe", "no readable key id"),
        (b"\x01\x02k:", "no readable key id"),
        (b"\x01\x02k1" + b"\x00" * 20, "truncated"),
        (f"{TEXT_PREFIX}k1", "no readable key id"),
        (f"{TEXT_PREFIX}k 1:abc", "no readable key id"),
        (f"{TEXT_PREFIX}k1:not base64!", "not base64url"),
        (f"{TEXT_PREFIX}k1:é", "not base64url"),
        (f"{TEXT_PREFIX}k1:" + base64.urlsafe_b64encode(b"short").decode(), "truncated"),
        (b"plain bytes", "in no envelope APP_DATA_KEYS reads"),
        ("plain text", "in no envelope APP_DATA_KEYS reads"),
        (b"", "in no envelope"),
    ],
)
def test_what_is_no_value_of_the_ring_is_refused_by_name(stored: bytes | str, message: str) -> None:
    with pytest.raises(DecryptionError, match=message):
        ring_of("k1").open(stored, "t.c")


def test_kurvenschmiedes_stored_values_open_and_the_kit_s_open_there() -> None:
    """Kurvenschmiede's ``encryption.seal`` and ``open_value`` as they ran, byte for byte."""
    key = base64.b64decode(PATTERN_KEY)
    ring = parse_key_ring(f"suite:{PATTERN_KEY}")
    header = bytes([1, 5]) + b"suite"
    nonce = os.urandom(12)
    theirs = header + nonce + AESGCM(key).encrypt(nonce, b"Gear B7", header + b"gears.title")
    assert ring.open(theirs, "gears.title") == b"Gear B7"
    ours = ring.seal(b"Gear B7", "gears.title")
    assert ours[:7] == header
    assert AESGCM(key).decrypt(ours[7:19], ours[19:], header + b"gears.title") == b"Gear B7"


def test_legacy_readers_are_asked_in_order_after_the_envelope() -> None:
    asked: list[str] = []

    class Reader:
        def __init__(self, name: str, prefix: bytes) -> None:
            self.name, self.prefix = name, prefix

        def open(self, stored: bytes, context: bytes) -> bytes | None:
            asked.append(self.name)
            return stored[len(self.prefix) :] + b"@" + context if stored.startswith(self.prefix) else None

    ring = parse_key_ring(new_key_entry("k1"), legacy=[Reader("first", b"one:"), Reader("second", b"two:")])
    assert ring.legacy[0].__class__ is Reader
    assert ring.open("two:x", "t.c") == b"x@t.c" and asked == ["first", "second"]
    assert ring.open(b"one:y", b"t.c") == b"y@t.c"
    ring.open(ring.seal(b"z", "t.c"), "t.c")
    assert asked == ["first", "second", "first"]  # the envelope asks no reader


def test_a_ring_reads_kurvenschmiedes_setting_wrapped_and_as_a_secret() -> None:
    a, b = generate_key(), generate_key()
    for spec in (f"a:{a},b:{b}", f"  a: {a}\n b:{b} ,", SecretStr(f"a:{a}\r\nb:{b}")):
        ring = parse_key_ring(spec)
        assert ring.key_ids == ("a", "b") and ring.current == "a" and ring.name == "the key ring"
    assert repr(ring) == "KeyRing(current='a', key_ids=('a', 'b'))"
    assert a not in repr(ring)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("", "APP_DATA_KEYS holds no key"),
        (None, "APP_DATA_KEYS holds no key"),
        (" , \n", "APP_DATA_KEYS holds no key"),
        (PATTERN_KEY, r"entry 1 is not kid:base64key"),
        (f"a:{PATTERN_KEY},b c:{PATTERN_KEY}", r"entry 2 is not kid:base64key"),
        (f"{'x' * 33}:{PATTERN_KEY}", "entry 1"),
        ("k1:not base64", "the key 'k1' is not valid base64"),
        (f"k1:{base64.b64encode(os.urandom(16)).decode()}", "the key 'k1' is 16 bytes; AES-256 needs 32"),
        (f"k1:{generate_key()},k1:{generate_key()}", "the key id 'k1' is on the ring twice"),
        (f"a:{PATTERN_KEY},b:{PATTERN_KEY}", "the keys 'a' and 'b' are the same key; a new id needs a new key"),
    ],
)
def test_a_ring_that_cannot_be_read_is_refused_without_a_character_of_a_key(spec: str | None, message: str) -> None:
    with pytest.raises(KeyRingError, match=message) as refused:
        parse_key_ring(spec, name="APP_DATA_KEYS")
    assert PATTERN_KEY[:6] not in str(refused.value)


def test_a_ring_built_by_hand_is_held_to_the_same_rules() -> None:
    with pytest.raises(KeyRingError, match="a key id is"):
        KeyRing([("no:colons", b"k" * KEY_BYTES)])
    assert KeyRing([("k", b"k" * KEY_BYTES)]).current == "k"


def test_new_keys_are_random_and_named_for_the_day() -> None:
    assert len(base64.b64decode(generate_key())) == KEY_BYTES and generate_key() != generate_key()
    assert new_key_entry(today=date(2026, 12, 2)).startswith("k20261202:")
    assert new_key_entry("spring").startswith("spring:")
    kid, _, key = new_key_entry().partition(":")
    assert kid.startswith("k20") and len(kid) == 9 and parse_key_ring(f"{kid}:{key}").current == kid
    with pytest.raises(KeyRingError):
        new_key_entry("not ok")


@pytest.mark.parametrize(
    ("stored", "kid"),
    [
        (b"\x01\x02k1rest", "k1"),
        (f"{TEXT_PREFIX}k1:rest", "k1"),
        (f"{TEXT_PREFIX}k1", None),
        (f"{TEXT_PREFIX}k 1:rest", None),
        ("enc:v1:abc", None),
        (b"\x02\x02k1", None),
        (b"\x01", None),
        (b"\x01\x05k1", None),
        (b"\x01\x02\xc3\xa9", None),
        (b"\x01\x02k:", None),
        (b"", None),
    ],
)
def test_the_key_id_is_read_from_the_header_alone(stored: bytes | str, kid: str | None) -> None:
    assert key_id_of(stored) == kid


def test_a_keyed_digest_is_stable_under_one_key_and_per_purpose() -> None:
    """Kurvenschmiede's ``keyed_digest``, its bytes kept with ``label=b"kurvenschmiede/"``."""
    import hashlib
    import hmac

    ring = parse_key_ring(f"suite:{PATTERN_KEY}")
    digest = ring.keyed_digest(b"file", "feedback-attachment")
    assert digest == ring.keyed_digest(b"file", "feedback-attachment") != hashlib.sha256(b"file").hexdigest()
    assert digest != ring.keyed_digest(b"file", "another-purpose")
    subkey = hmac.new(base64.b64decode(PATTERN_KEY), b"kurvenschmiede/feedback-attachment", hashlib.sha256).digest()
    theirs = hmac.new(subkey, b"file", hashlib.sha256).hexdigest()
    assert ring.keyed_digest(b"file", "feedback-attachment", label=b"kurvenschmiede/") == theirs
    assert DEFAULT_DIGEST_LABEL == b"eifi1/"
    rotated = parse_key_ring(f"next:{generate_key()},suite:{PATTERN_KEY}")
    assert rotated.keyed_digest(b"file", "feedback-attachment") != digest


def test_shared_and_weak_keys_are_named_by_id() -> None:
    key = generate_key()
    ring = parse_key_ring(f"mine:{generate_key()},dev:{key},zeros:{base64.b64encode(bytes(32)).decode()}")
    assert ring.shares_keys_with(parse_key_ring(f"x:{key}")) == ("dev",)
    assert ring.weak_key_ids() == ("zeros",)


def test_a_ring_source_is_the_ring_or_a_function_answering_it() -> None:
    ring = ring_of("k1")
    assert resolve_ring(ring) is ring and resolve_ring(lambda: ring) is ring
