"""The ways onto the ring (0.34): kastlan's ``enc1:`` values and ``KENC1`` files under its one
derived key, the seal's ``enc:v1:`` values, and the ring as the account layer's seal — each
opening what the app stored, as the app stored it."""

from __future__ import annotations

import base64
import os

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from eifi1_server_kit.at_rest import (
    TEXT_PREFIX,
    DecryptionError,
    KeyRing,
    KeyRingError,
    PrefixedAesGcm,
    RingSeal,
    SecretBoxFormat,
    derive_key,
    new_key_entry,
    parse_key_ring,
)
from eifi1_server_kit.auth.ports import SecretSeal
from eifi1_server_kit.auth.seal import (
    SecretBox,
    SecretKeyMissingError,
    SecretUnreadableError,
    totp_pending_secret_aad,
    totp_secret_aad,
)

ROOT = "a-root-secret-made-up-for-this-test-only"
KASTLAN_INFO = b"kastlan data at rest v1"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def kastlan_key(root: str = ROOT) -> bytes:
    """kastlan's ``at_rest._aead``, its derivation as it ran."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=KASTLAN_INFO).derive(root.encode())


def kastlan_value(plain: str, label: str, root: str = ROOT) -> str:
    """kastlan's ``encrypt_value``: ``enc1:`` and base64url of nonce ‖ ciphertext ‖ tag, the label as AAD."""
    nonce = os.urandom(12)
    return (
        "enc1:"
        + base64.urlsafe_b64encode(
            nonce + AESGCM(kastlan_key(root)).encrypt(nonce, plain.encode(), label.encode())
        ).decode()
    )


def kastlan_file(data: bytes) -> bytes:
    """kastlan's ``encrypt_file``: ``KENC1\\0``, nonce ‖ ciphertext ‖ tag, ``b"file"`` as AAD."""
    nonce = os.urandom(12)
    return b"KENC1\x00" + nonce + AESGCM(kastlan_key()).encrypt(nonce, data, b"file")


def test_kastlans_derivation_is_hkdf_sha256() -> None:
    assert derive_key(ROOT, info=KASTLAN_INFO) == derive_key(ROOT.encode(), info=KASTLAN_INFO) == kastlan_key()
    assert derive_key(ROOT, info=b"another purpose") != kastlan_key()
    assert derive_key(ROOT, info=KASTLAN_INFO, salt=b"s") != kastlan_key()


def test_kastlans_values_and_files_open_on_a_ring_that_carries_its_key() -> None:
    root = derive_key(ROOT, info=KASTLAN_INFO)
    ring = parse_key_ring(
        new_key_entry("k1"),
        name="KASTLAN_DATA_KEYS",
        legacy=[PrefixedAesGcm(b"enc1:", [root]), PrefixedAesGcm(b"KENC1\x00", [root], base64=False)],
    )
    iban = kastlan_value("CH93 0076 2011 6238 5295 7", "bank_accounts.iban")
    assert ring.open(iban, "bank_accounts.iban") == b"CH93 0076 2011 6238 5295 7"
    assert ring.open(kastlan_file(b"%PDF-1.7"), "file") == b"%PDF-1.7"
    with pytest.raises(DecryptionError, match=r"legacy value in estates\.qr_iban opens under none"):
        ring.open(iban, "estates.qr_iban")  # its column is in the associated data
    assert not ring.is_current(iban)


def test_a_legacy_format_tries_its_keys_in_order() -> None:
    other = derive_key("another-root-made-up-for-this-test", info=KASTLAN_INFO)
    reader = PrefixedAesGcm(b"enc1:", [other, kastlan_key()])
    assert reader.open(kastlan_value("x", "t.c").encode(), b"t.c") == b"x"
    assert reader.open(b"enc2:abc", b"t.c") is None
    assert repr(reader) == "PrefixedAesGcm(prefix=b'enc1:', keys=2, base64=True)"


@pytest.mark.parametrize(
    ("stored", "message"),
    [
        (b"enc1:not base64!", "not base64url"),
        (b"enc1:\xff", "not base64url"),
        (b"enc1:" + base64.urlsafe_b64encode(b"short"), "truncated"),
    ],
)
def test_a_legacy_value_that_is_not_one_is_refused(stored: bytes, message: str) -> None:
    with pytest.raises(DecryptionError, match=message):
        PrefixedAesGcm(b"enc1:", [kastlan_key()]).open(stored, b"t.c")


def test_a_legacy_format_needs_a_prefix_and_real_keys() -> None:
    with pytest.raises(ValueError, match="empty one would claim every value"):
        PrefixedAesGcm(b"", [kastlan_key()])
    for keys in ([], [b"short"]):
        with pytest.raises(KeyRingError, match="at least one key, each 32 bytes"):
            PrefixedAesGcm(b"enc1:", keys)


def test_the_seals_values_open_through_the_box_that_sealed_them() -> None:
    """keksdose's ``secret_box`` values, under its label, on a ring."""
    box = SecretBox("operator-key-made-up-for-this-test", label=b"keksdose.secret_box.v1")
    sealed = box.seal(SECRET, aad=totp_secret_aad(42))
    ring = parse_key_ring(new_key_entry("k1"), legacy=[SecretBoxFormat(box)])
    assert ring.open(sealed, totp_secret_aad(42)) == SECRET.encode()
    with pytest.raises(DecryptionError, match=r"users\.totp_pending_secret:42 does not open"):
        ring.open(sealed, totp_pending_secret_aad(42))
    with pytest.raises(DecryptionError, match="does not open"):
        SecretBoxFormat(box).open("enc:v1:é".encode(), b"x")
    assert SecretBoxFormat(box).open(b"ring:v1:x", b"x") is None


def test_the_ring_is_the_account_layers_seal_and_still_opens_the_boxs_values() -> None:
    box = SecretBox("operator-key-made-up-for-this-test")
    by_box = box.seal(SECRET, aad=totp_secret_aad(7))
    ring = parse_key_ring(new_key_entry("k1"), legacy=[SecretBoxFormat(box)])
    seal: SecretSeal = RingSeal(lambda: ring)
    by_ring = seal.seal(SECRET, aad=totp_secret_aad(7))
    assert by_ring.startswith(f"{TEXT_PREFIX}k1:") and SECRET not in by_ring and len(by_ring) < 255
    assert seal.unseal(by_ring, aad=totp_secret_aad(7)) == seal.unseal(by_box, aad=totp_secret_aad(7)) == SECRET
    with pytest.raises(SecretUnreadableError, match="does not open"):
        seal.unseal(by_ring, aad=totp_secret_aad(8))
    with pytest.raises(SecretUnreadableError):
        RingSeal(ring).unseal(ring.seal_text(b"\xff\xfe", b"x"), aad=b"x")


def test_a_ring_that_cannot_be_had_is_the_seals_missing_key() -> None:
    def unset() -> KeyRing:
        return parse_key_ring("", name="APP_DATA_KEYS")

    with pytest.raises(SecretKeyMissingError, match="APP_DATA_KEYS holds no key"):
        RingSeal(unset).seal(SECRET, aad=b"x")
    with pytest.raises(SecretKeyMissingError, match="APP_DATA_KEYS holds no key"):
        RingSeal(unset).unseal("x", aad=b"x")


def test_the_seal_keys_are_not_the_rings() -> None:
    """The seal hashes ANY string into a key (keksdose's), the ring takes 32 random bytes only:
    an operator string is no ring entry."""
    with pytest.raises(KeyRingError):
        parse_key_ring("operator-key-made-up-for-this-test")
