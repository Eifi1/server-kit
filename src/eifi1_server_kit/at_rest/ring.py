"""The key ring: several keys, one current; every value names the key it was sealed under.

Kurvenschmiede ``infrastructure/encryption.py`` (step 2d) is the canon, byte for byte: its stored
values open unchanged. A value is AES-256-GCM under one of the ring's keys, in one of two forms
that hold the same ciphertext:

* **bytes** (a ``bytea`` column, Kurvenschmiede's)::

      0x01 | len(kid) | kid (ASCII) | nonce (12) | ciphertext ‖ tag (16)

* **text** (a ``text`` column, or a port that answers a ``str``)::

      ring:v1:<kid>:<base64url( nonce (12) | ciphertext ‖ tag (16) )>

**The associated data** is the bytes form's header (``0x01 | len(kid) | kid``) and the
context — ``table.column`` for a column, or whatever the caller binds the value to (the seal's
``users.totp_secret:<id>``). A value moved to another column or row, or relabelled as being
under another key, fails the tag instead of reading as something. Both forms bind the same
header, so one turns into the other without a key.

**The ring.** The first key seals, every key opens; the id in a value says which. Rotating is
"add a new key after the current one and deploy; once every instance opens it, move it first and
deploy; re-seal what is under the others (:func:`eifi1_server_kit.at_rest.rotation.rotate`); take
the old one off" — two deploys, so no instance seals under a key another cannot open yet
(:mod:`eifi1_server_kit.at_rest.rotation`). A ring that lost a key still says, by name, which key
a value needs — the seal's trial decryption could not.

**Failing loudly is the point** (Kurvenschmiede's): a tampered byte, a value under a key not on
the ring, or a ciphertext in the wrong place raises :class:`DecryptionError` — never ``None``,
never the stored bytes. A quietly empty title is a data loss nobody finds until the backup is
gone.

**Legacy formats** (:class:`LegacyFormat`): a value that is not in the ring's envelope is
offered to the ring's legacy readers in order — kastlan's ``enc1:`` values under its one derived
key, the seal's ``enc:v1:`` (:mod:`eifi1_server_kit.at_rest.formats`). That is how an app moves
onto the ring without a flag day: the old values read, new ones are sealed by the ring, and the
rotation re-seals the rest.

The crypto is pyca's ``cryptography`` (the ``seal`` extra), imported when a value is sealed or
opened; parsing a ring and its errors need nothing.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
from collections.abc import Callable, Iterable
from datetime import date
from typing import Any, Literal, Protocol

from pydantic import SecretStr

from eifi1_server_kit.clock import utc_now

__all__ = [
    "DEFAULT_DIGEST_LABEL",
    "ENVELOPE_VERSION",
    "KEY_BYTES",
    "KEY_ID_PATTERN",
    "TEXT_PREFIX",
    "Context",
    "DecryptionError",
    "KeyRing",
    "KeyRingError",
    "LegacyFormat",
    "RingSource",
    "SealWrites",
    "Stored",
    "generate_key",
    "key_id_of",
    "new_key_entry",
    "parse_key_ring",
    "resolve_ring",
]

#: The first byte of the bytes form, and the ``v1`` of the text form. A second layout is a second
#: number, and the ring reads every number it knows.
ENVELOPE_VERSION = 1
#: The text form's start. Punctuated, so a base32 or base64 value never collides with it, and
#: unlike the seal's ``enc:v1:`` and kastlan's ``enc1:``, so all three read during a migration.
TEXT_PREFIX = "ring:v1:"
#: AES-256: every key on a ring is 32 random bytes, written as base64.
KEY_BYTES = 32
#: A key id: 1–32 letters, digits, ``_``, ``.`` or ``-`` (Kurvenschmiede's). Never a colon, so the
#: text form splits once.
KEY_ID_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,32}")
#: :meth:`KeyRing.keyed_digest`'s domain separation; Kurvenschmiede passes ``b"kurvenschmiede/"``
#: so its stored digests stay what they were.
DEFAULT_DIGEST_LABEL = b"eifi1/"

#: AES-GCM's standard nonce, 96 bits, fresh and random for every value.
_NONCE_BYTES = 12
_TAG_BYTES = 16
_VERSION_BYTE = bytes([ENVELOPE_VERSION])
#: Fewer distinct byte values than this in a key is no random key (a template's zeros).
_MIN_DISTINCT_BYTES = 16
#: Entries are separated by commas or line breaks (a secret store may wrap the value).
_ENTRY_SEPARATORS = re.compile(r"[,\n]")

#: What a value is bound to: ``"table.column"``, or the bytes a caller binds it with.
type Context = str | bytes
#: A stored value as a driver hands it back.
type Stored = bytes | bytearray | memoryview | str
#: What a seal writes (0.35): ``"ring"``, the ring's own envelope, or ``"secret_box"``, the seal's
#: ``enc:v1:`` through the ring's :class:`~eifi1_server_kit.at_rest.formats.SecretBoxFormat` — for
#: the release that already reads both and must not yet write what the release before it cannot
#: open. :class:`~eifi1_server_kit.at_rest.formats.RingSeal` writes it, and a
#: :class:`~eifi1_server_kit.at_rest.sql.SealedColumn` carries it, so the rotation leaves alone a
#: column whose seal still writes the box's values.
type SealWrites = Literal["ring", "secret_box"]
_SEAL_WRITES: tuple[SealWrites, ...] = ("ring", "secret_box")


def _check_writes(writes: object) -> None:
    """:class:`ValueError` for anything that is not a :data:`SealWrites`: a typo is never read
    as either."""
    if writes not in _SEAL_WRITES:
        raise ValueError(f"writes is one of {', '.join(map(repr, _SEAL_WRITES))}, not {writes!r}")


class KeyRingError(ValueError):
    """The key ring cannot be read: an entry that is not ``kid:base64key``, a key that is not 32
    bytes, an id or a key twice, or no key at all. The message names the entry by its id or its
    position, never by any of its characters: a mistyped entry may be a key."""


class DecryptionError(RuntimeError):
    """A stored value did not open: tampered, moved to another column or row, under a key that
    is not on the ring, or in no format the ring reads. Never swallowed — the operator's to mend,
    never the person's (a 500, not a 4xx)."""


class LegacyFormat(Protocol):
    """A reader for values stored before the ring, offered every value that is not in the
    ring's envelope (:mod:`eifi1_server_kit.at_rest.formats` has kastlan's and the seal's)."""

    def open(self, stored: bytes, context: bytes) -> bytes | None:
        """The plaintext; ``None`` when the value is not in this format; :class:`DecryptionError`
        when it is and does not open. A text value arrives as its UTF-8 bytes."""
        ...


def _aesgcm() -> Any:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise ImportError(
            "eifi1_server_kit.at_rest needs cryptography: install the kit with its seal extra, eifi1-server-kit[seal]."
        ) from exc
    return AESGCM


def _context_bytes(context: Context) -> bytes:
    return context.encode("utf-8") if isinstance(context, str) else bytes(context)


def _where(context: bytes) -> str:
    """The context for a message: a column's or a row's name, never a value."""
    return context.decode("utf-8", errors="replace")


def _header(kid: str) -> bytes:
    encoded = kid.encode("ascii")
    return _VERSION_BYTE + bytes([len(encoded)]) + encoded


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), altchars=b"-_", validate=True)


class KeyRing:
    """The keys the server holds: ``current`` seals, every one opens.

    * ``keys`` — ``(kid, key)`` pairs, the current one first: each id matches
      :data:`KEY_ID_PATTERN`, each key is :data:`KEY_BYTES` bytes, and neither an id nor a key is
      on the ring twice (a "new" id over the old key would be a rotation that rotates nothing).
      :func:`parse_key_ring` reads them from the setting.
    * ``name`` — what the messages call the ring: the variable to fix
      (``KURVENSCHMIEDE_DATA_KEYS``).
    * ``legacy`` — the :class:`LegacyFormat` readers for values stored before the ring.

    Its ``repr`` names the ids only. It compares and hashes by identity.
    """

    __slots__ = ("_aeads", "_keys", "_legacy", "current", "name")

    def __init__(
        self, keys: Iterable[tuple[str, bytes]], *, name: str = "the key ring", legacy: Iterable[LegacyFormat] = ()
    ) -> None:
        ring: dict[str, bytes] = {}
        owners: dict[bytes, str] = {}
        for kid, key in keys:
            if not KEY_ID_PATTERN.fullmatch(kid):
                raise KeyRingError(f"{name}: a key id is 1–32 letters, digits, '_', '.' or '-'")
            if len(key) != KEY_BYTES:
                raise KeyRingError(f"{name}: the key {kid!r} is {len(key)} bytes; AES-256 needs {KEY_BYTES}")
            if kid in ring:
                raise KeyRingError(f"{name}: the key id {kid!r} is on the ring twice")
            if key in owners:
                raise KeyRingError(
                    f"{name}: the keys {owners[key]!r} and {kid!r} are the same key; a new id needs a new key"
                )
            ring[kid] = bytes(key)
            owners[ring[kid]] = kid
        if not ring:
            raise KeyRingError(f"{name} holds no key")
        self._keys = ring
        self._legacy = tuple(legacy)
        self._aeads: dict[str, Any] = {}
        self.current = next(iter(ring))
        self.name = name

    @property
    def key_ids(self) -> tuple[str, ...]:
        """Every id on the ring, the current one first."""
        return tuple(self._keys)

    @property
    def legacy(self) -> tuple[LegacyFormat, ...]:
        """The legacy readers, in the order they are tried."""
        return self._legacy

    def __repr__(self) -> str:
        return f"KeyRing(current={self.current!r}, key_ids={self.key_ids!r})"

    def _aead(self, kid: str) -> Any:
        if kid not in self._aeads:
            self._aeads[kid] = _aesgcm()(self._keys[kid])
        return self._aeads[kid]

    def _encrypt(self, plaintext: bytes, context: Context) -> tuple[bytes, bytes]:
        header = _header(self.current)
        nonce = os.urandom(_NONCE_BYTES)
        sealed: bytes = self._aead(self.current).encrypt(nonce, bytes(plaintext), header + _context_bytes(context))
        return header, nonce + sealed

    def seal(self, plaintext: bytes, context: Context) -> bytes:
        """``plaintext`` under the current key, bound to ``context``, in the bytes form."""
        header, body = self._encrypt(plaintext, context)
        return header + body

    def seal_text(self, plaintext: bytes, context: Context) -> str:
        """``plaintext`` under the current key, bound to ``context``, in the text form."""
        _, body = self._encrypt(plaintext, context)
        return f"{TEXT_PREFIX}{self.current}:{base64.urlsafe_b64encode(body).decode('ascii')}"

    def open(self, stored: Stored, context: Context) -> bytes:
        """The plaintext of a value sealed for ``context``, in either form or a legacy format;
        :class:`DecryptionError` when it does not open."""
        bound = _context_bytes(context)
        if isinstance(stored, str):
            if stored.startswith(TEXT_PREFIX):
                kid, separator, body = stored[len(TEXT_PREFIX) :].partition(":")
                if not separator or not KEY_ID_PATTERN.fullmatch(kid):
                    raise DecryptionError(f"A value in {_where(bound)} has no readable key id")
                try:
                    raw = _b64decode(body)
                except binascii.Error, ValueError, UnicodeEncodeError:
                    raise DecryptionError(f"A value in {_where(bound)} is not base64url after its key id") from None
                return self._open(kid, raw, bound)
            data = stored.encode("utf-8")
        else:
            data = bytes(stored)
            if data[:1] == _VERSION_BYTE:
                kid_or_none = key_id_of(data)
                if kid_or_none is None:
                    raise DecryptionError(f"A value in {_where(bound)} has no readable key id")
                return self._open(kid_or_none, data[len(_header(kid_or_none)) :], bound)
        for reader in self._legacy:
            opened = reader.open(data, bound)
            if opened is not None:
                return opened
        raise DecryptionError(
            f"A value in {_where(bound)} is in no envelope {self.name} reads, nor in a legacy format it was given"
        )

    def _open(self, kid: str, body: bytes, context: bytes) -> bytes:
        if kid not in self._keys:
            raise DecryptionError(
                f"A value in {_where(context)} is sealed under the key {kid!r}, which is not on {self.name} "
                f"(it holds {', '.join(self._keys)}). Put that key back on the ring to read it"
            )
        if len(body) < _NONCE_BYTES + _TAG_BYTES:
            raise DecryptionError(f"A value in {_where(context)} is truncated")
        from cryptography.exceptions import InvalidTag

        try:
            plain: bytes = self._aead(kid).decrypt(body[:_NONCE_BYTES], body[_NONCE_BYTES:], _header(kid) + context)
        except InvalidTag:
            raise DecryptionError(
                f"A value in {_where(context)} does not open under the key {kid!r}: it was altered, or written into "
                "another column or row, or the key under that id is not the key it was sealed with"
            ) from None
        return plain

    def is_current(self, stored: Stored) -> bool:
        """Is the value in the ring's envelope under the current key? ``False`` for every other
        key and for a legacy value: what a rotation still has to re-seal."""
        return key_id_of(stored) == self.current

    def keyed_digest(self, data: bytes, purpose: str, *, label: bytes = DEFAULT_DIGEST_LABEL) -> str:
        """A hex digest of ``data`` only the holder of the ring can compute (Kurvenschmiede's).

        For a value the database looks up by, and so stores in the clear, that is derived from
        content it must not give away: a content-addressed attachment's key, where a bare
        ``sha256`` would let somebody holding a dump confirm that a file they have was uploaded.
        HMAC-SHA256 under a subkey of the CURRENT key, one per ``purpose`` (and ``label``), so two
        uses never compare. A rotation changes the answer for new values and leaves stored ones
        as they are: what was stored is still found by what was stored.
        """
        subkey = hmac.new(self._keys[self.current], label + purpose.encode("utf-8"), hashlib.sha256).digest()
        return hmac.new(subkey, data, hashlib.sha256).hexdigest()

    def shares_keys_with(self, other: KeyRing) -> tuple[str, ...]:
        """The ids on this ring whose key ``other`` holds too, under any id: a deployment's ring
        against the keys the repository ships."""
        theirs = set(other._keys.values())
        return tuple(kid for kid, key in self._keys.items() if key in theirs)

    def weak_key_ids(self) -> tuple[str, ...]:
        """The ids whose key is no random key — fewer than 16 distinct bytes in 32 (a template's
        zeros, a typed pattern); a random key has about 30."""
        return tuple(kid for kid, key in self._keys.items() if len(set(key)) < _MIN_DISTINCT_BYTES)


#: A ring, or the app's function answering the ring configured right now (read at every value,
#: so a test that changes the setting is heard; the app caches the parse).
type RingSource = KeyRing | Callable[[], KeyRing]


def resolve_ring(source: RingSource) -> KeyRing:
    """The ring itself, or what the app's function answers now."""
    return source if isinstance(source, KeyRing) else source()


def _plain(spec: str | SecretStr | None) -> str:
    return spec.get_secret_value() if isinstance(spec, SecretStr) else spec or ""


def _entries(spec: str | SecretStr | None, name: str) -> list[tuple[str, str, bytes]]:
    """``(kid, key as written, key)`` for each entry, in order; :class:`KeyRingError` for one
    that is not ``kid:base64key``."""
    entries: list[tuple[str, str, bytes]] = []
    raw_entries = (entry.strip() for entry in _ENTRY_SEPARATORS.split(_plain(spec)))
    for position, entry in enumerate((entry for entry in raw_entries if entry), start=1):
        kid, separator, encoded = entry.partition(":")
        kid, encoded = kid.strip(), encoded.strip()
        if not separator or not KEY_ID_PATTERN.fullmatch(kid):
            raise KeyRingError(
                f"{name}: entry {position} is not kid:base64key (a key id of 1–32 letters, digits, '_', '.' or '-', "
                "a colon, the key)"
            )
        try:
            key = base64.b64decode(encoded, validate=True)
        except binascii.Error, ValueError:
            raise KeyRingError(f"{name}: the key {kid!r} is not valid base64") from None
        entries.append((kid, encoded, key))
    return entries


def parse_key_ring(
    spec: str | SecretStr | None, *, name: str = "the key ring", legacy: Iterable[LegacyFormat] = ()
) -> KeyRing:
    """``kid:base64key[,kid:base64key…]`` → a :class:`KeyRing` whose first key is current
    (Kurvenschmiede's ``KURVENSCHMIEDE_DATA_KEYS``, read unchanged)::

        ring = parse_key_ring(settings.data_keys, name="KURVENSCHMIEDE_DATA_KEYS")

    Entries are separated by commas or line breaks, with whitespace around them, so the value
    may come wrapped from a secret store. A key is standard base64 of exactly 32 bytes
    (:func:`generate_key`). Anything else — an empty ring included — is a :class:`KeyRingError`
    naming the entry: a half-read ring is a ring that cannot open half the data.
    """
    return KeyRing(((kid, key) for kid, _, key in _entries(spec, name)), name=name, legacy=legacy)


def generate_key() -> str:
    """A fresh 256-bit key, base64: what follows ``kid:``."""
    return base64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")


def new_key_entry(kid: str | None = None, *, today: date | None = None) -> str:
    """A ring entry with a fresh key, ``kid:base64key``; the id ``k<YYYYMMDD>`` unless given
    (Kurvenschmiede's ``reencrypt --new-key``: a date says which key is the newer, while it
    waits after the current one for a deploy and once it is first). It goes on AFTER the current
    key; to the front a deploy later (:mod:`eifi1_server_kit.at_rest.rotation`)."""
    chosen = kid if kid is not None else f"k{(today or utc_now().date()):%Y%m%d}"
    if not KEY_ID_PATTERN.fullmatch(chosen):
        raise KeyRingError("a key id is 1–32 letters, digits, '_', '.' or '-'")
    return f"{chosen}:{generate_key()}"


def key_id_of(stored: Stored) -> str | None:
    """The id of the key a value is sealed under, read from its header without opening it;
    ``None`` for a value in no envelope of the ring (a legacy value, or none at all). The header
    is enough: a rotation's status reads only the first bytes of a value."""
    if isinstance(stored, str):
        if not stored.startswith(TEXT_PREFIX):
            return None
        kid, separator, _ = stored[len(TEXT_PREFIX) :].partition(":")
        return kid if separator and KEY_ID_PATTERN.fullmatch(kid) else None
    data = bytes(stored)
    if data[:1] != _VERSION_BYTE or len(data) < 2:
        return None
    try:
        kid = data[2 : 2 + data[1]].decode("ascii")
    except UnicodeDecodeError:
        return None
    return kid if len(kid) == data[1] and KEY_ID_PATTERN.fullmatch(kid) else None
