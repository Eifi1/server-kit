"""The ways onto the ring: the formats values were sealed in before it, and the ring as the
account layer's seal.

* :class:`PrefixedAesGcm` — a legacy envelope ``prefix ‖ nonce(12) ‖ ciphertext ‖ tag(16)``,
  base64url after the prefix or raw, AES-256-GCM with the context alone as the associated data,
  its keys tried in order. kastlan's two (``infrastructure/at_rest.py``): ``enc1:`` in a text
  column, ``KENC1\\0`` on a file, both under one key :func:`derive_key` makes from its root secret.
* :class:`SecretBoxFormat` — the seal's ``enc:v1:`` values (0.32, keksdose's ``secret_box``),
  opened by the :class:`~eifi1_server_kit.auth.seal.SecretBox` that sealed them.
* :class:`RingSeal` — the ring as the account layer's
  :class:`~eifi1_server_kit.auth.ports.SecretSeal`: the TOTP secret sealed by the ring, in its
  text form, with the box's values still opening while the rotation re-seals them; or, for the
  release before (``writes="secret_box"``, 0.35), reading both and still writing the box's
  ``enc:v1:``, so a rollback past it opens every value.

Each is given to :func:`~eifi1_server_kit.at_rest.parse_key_ring` as ``legacy=``; the ring offers
them every value that is not in its own envelope. Take a reader off once
:func:`~eifi1_server_kit.at_rest.rotation.key_status` counts no ``(legacy)`` value left: until
then a value only it opens would fail.
"""

from __future__ import annotations

import binascii
from collections.abc import Sequence
from typing import TYPE_CHECKING

from eifi1_server_kit.at_rest.ring import (
    KEY_BYTES,
    DecryptionError,
    KeyRing,
    KeyRingError,
    RingSource,
    SealWrites,
    _aesgcm,
    _b64decode,
    _check_writes,
    _where,
    resolve_ring,
)
from eifi1_server_kit.auth.seal import (
    SEALED_PREFIX,
    SecretKeyMissingError,
    SecretSealError,
    SecretUnreadableError,
)

if TYPE_CHECKING:
    from sqlalchemy import Table

    from eifi1_server_kit.at_rest.sql import ColumnContext, SealedColumn
    from eifi1_server_kit.auth.seal import SecretBox

__all__ = ["PrefixedAesGcm", "RingSeal", "SecretBoxFormat", "derive_key"]

_NONCE_BYTES = 12
_TAG_BYTES = 16


def derive_key(material: str | bytes, *, info: bytes, salt: bytes | None = None) -> bytes:
    """A 32-byte key derived from a secret with HKDF-SHA256 — kastlan's at-rest key::

        derive_key(settings.totp_seal_key or settings.jwt_secret, info=b"kastlan data at rest v1")

    For READING what such a key sealed (:class:`PrefixedAesGcm`). The ring's own keys are random,
    never derived: a derived key ties its data to another secret, so losing or rotating that one
    loses this data too (kastlan's "losing that secret now loses the files and bank details")."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    secret = material.encode("utf-8") if isinstance(material, str) else material
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=salt, info=info).derive(secret)


class PrefixedAesGcm:
    """A :class:`~eifi1_server_kit.at_rest.LegacyFormat`: ``prefix ‖ nonce(12) ‖ ciphertext ‖
    tag(16)``, AES-256-GCM, the context alone as the associated data. kastlan's::

        root = derive_key(settings.totp_seal_key or settings.jwt_secret, info=b"kastlan data at rest v1")
        values = PrefixedAesGcm(b"enc1:", [root])                # text columns, base64url
        files = PrefixedAesGcm(b"KENC1\\x00", [root], base64=False)  # files, raw; context "file"

    * ``keys`` — 32-byte AES keys, tried in order;
    * ``base64`` — the body after the prefix is base64url text (``True``) or the raw bytes.

    ``None`` for a value without the prefix; :class:`~eifi1_server_kit.at_rest.DecryptionError`
    for one with it that no key opens.
    """

    def __init__(self, prefix: bytes, keys: Sequence[bytes], *, base64: bool = True) -> None:
        if not prefix:
            raise ValueError("a legacy format is told apart by its prefix; an empty one would claim every value")
        if not keys or any(len(key) != KEY_BYTES for key in keys):
            raise KeyRingError(f"a legacy format needs at least one key, each {KEY_BYTES} bytes")
        self.prefix = bytes(prefix)
        self._keys = tuple(bytes(key) for key in keys)
        self.base64 = base64

    def __repr__(self) -> str:
        return f"PrefixedAesGcm(prefix={self.prefix!r}, keys={len(self._keys)}, base64={self.base64})"

    def open(self, stored: bytes, context: bytes) -> bytes | None:
        if not stored.startswith(self.prefix):
            return None
        body = stored[len(self.prefix) :]
        if self.base64:
            try:
                body = _b64decode(body.decode("ascii"))
            except binascii.Error, ValueError, UnicodeDecodeError:
                raise DecryptionError(f"A legacy value in {_where(context)} is not base64url") from None
        if len(body) < _NONCE_BYTES + _TAG_BYTES:
            raise DecryptionError(f"A legacy value in {_where(context)} is truncated")
        from cryptography.exceptions import InvalidTag

        aesgcm = _aesgcm()
        for key in self._keys:
            try:
                plain: bytes = aesgcm(key).decrypt(body[:_NONCE_BYTES], body[_NONCE_BYTES:], context)
            except InvalidTag:
                continue
            return plain
        raise DecryptionError(
            f"A legacy value in {_where(context)} opens under none of its format's {len(self._keys)} key(s)"
        )


class SecretBoxFormat:
    """A :class:`~eifi1_server_kit.at_rest.LegacyFormat` for the seal's ``enc:v1:`` values,
    opened by the box that sealed them (its keys and its label: keksdose's
    ``SecretBox(keys, label=b"keksdose.secret_box.v1")``). The context is the seal's AAD
    (``totp_secret_aad(user_id)``)."""

    def __init__(self, box: SecretBox) -> None:
        self.box = box

    def open(self, stored: bytes, context: bytes) -> bytes | None:
        if not stored.startswith(SEALED_PREFIX.encode("ascii")):
            return None
        try:
            return self.box.unseal(stored.decode("ascii"), aad=context).encode("utf-8")
        except (SecretSealError, UnicodeDecodeError) as exc:
            raise DecryptionError(f"A sealed value in {_where(context)} does not open: {exc}") from None


class RingSeal:
    """The ring as the account layer's :class:`~eifi1_server_kit.auth.ports.SecretSeal`: a
    secret sealed in the ring's text form (``ring:v1:<kid>:…``), bound to ``aad``::

        old_box = SecretBox(settings.totp_keys, label=KDF_LABEL)  # what sealed them so far
        ring = parse_key_ring(settings.data_keys, name="KEKSDOSE_DATA_KEYS", legacy=[SecretBoxFormat(old_box)])
        AuthDeps(..., secret_seal=RingSeal(ring))

    Values the box sealed still open; every new one, and every one the rotation re-seals
    (``seal.column(users, "totp_secret", context=lambda key: totp_secret_aad(key[0]))``), is the
    ring's. The errors are the seal's, as the port says: a ring that
    cannot be had (the source raises :class:`~eifi1_server_kit.at_rest.KeyRingError`) is
    :class:`~eifi1_server_kit.auth.seal.SecretKeyMissingError`, a value that does not open
    :class:`~eifi1_server_kit.auth.seal.SecretUnreadableError` — the two-factor routes' 503.

    **Two releases, so a rollback never meets a value it cannot open** (0.35, keksdose's TOTP
    secrets): the first ``ring:v1:`` value written is one the release before the ring cannot
    read, and rolling back to it would lose that account's second factor. So the move is phased
    with ``writes`` (:data:`SealWrites`):

    * release N, ``RingSeal(ring, writes="secret_box")`` — reads both, and seals every new value
      with the box of the ring's first :class:`SecretBoxFormat`, in ``enc:v1:``, which the
      release before opens with its plain ``SecretBox``. Release N is where the ring's keys are
      first configured, not N+1: a rollback from N+1 lands here and must open what N+1 wrote.
      The TOTP columns, built with :meth:`column`, are held back by the rotation, which would
      re-seal them in ``ring:v1:``;
    * release N+1, ``RingSeal(ring)`` (``writes="ring"``, the default) — writes ``ring:v1:``;
      rolling back to N still opens it, and N is the oldest release to roll back to from here.
      The same columns now rotate, and the :class:`SecretBoxFormat` comes off once
      :func:`~eifi1_server_kit.at_rest.rotation.key_status` counts no ``(legacy)`` value; the
      box's keys stay configured while N is a rollback target (N seals with them).

    With ``writes="secret_box"`` and no :class:`SecretBoxFormat` on the ring, sealing raises
    :class:`~eifi1_server_kit.auth.seal.SecretKeyMissingError`, as the box itself does without a
    key: nothing is written in another format instead.
    """

    def __init__(self, ring: RingSource, *, writes: SealWrites = "ring") -> None:
        _check_writes(writes)
        self.ring = ring
        self.writes: SealWrites = writes

    def _ring(self) -> KeyRing:
        try:
            return resolve_ring(self.ring)
        except KeyRingError as exc:
            raise SecretKeyMissingError(f"the key ring cannot be read: {exc}") from exc

    def seal(self, plaintext: str, *, aad: bytes) -> str:
        ring = self._ring()
        if self.writes == "secret_box":
            return _box_of(ring).seal(plaintext, aad=aad)
        return ring.seal_text(plaintext.encode("utf-8"), aad)

    def unseal(self, sealed: str, *, aad: bytes) -> str:
        ring = self._ring()
        try:
            return ring.open(sealed, aad).decode("utf-8")
        except (DecryptionError, UnicodeDecodeError) as exc:
            raise SecretUnreadableError(str(exc)) from exc

    def column(self, table: Table, column: str, *, context: ColumnContext) -> SealedColumn:
        """The rotation's entry for a column this seal writes (the ``sql`` extra), carrying its
        ``writes`` — so one object decides both what is written and what the rotation may do::

            totp_seal = RingSeal(active_ring, writes="secret_box")  # release N; N+1 drops writes=
            AuthDeps(..., secret_seal=totp_seal)
            columns = [
                *sealed_columns(Base.metadata),
                totp_seal.column(users, "totp_secret", context=lambda key: totp_secret_aad(key[0])),
            ]  # and the pending twin, under totp_pending_secret_aad

        While the seal writes ``"secret_box"`` the rotation holds the column back and its values
        stay as they are; flipped to ``"ring"``, the same list rotates them. Stored as text: a
        seal's values are strings."""
        from eifi1_server_kit.at_rest.sql import SealedColumn

        return SealedColumn(table, column, context, stored_as="text", writes=self.writes)


def _box_of(ring: KeyRing) -> SecretBox:
    """The box of the ring's first :class:`SecretBoxFormat`: what ``writes="secret_box"`` seals
    with, so every value written is one the ring reads."""
    for reader in ring.legacy:
        if isinstance(reader, SecretBoxFormat):
            return reader.box
    raise SecretKeyMissingError(
        f"{ring.name} carries no SecretBoxFormat, and this seal writes the box's enc:v1: values: "
        "give the ring legacy=[SecretBoxFormat(box)]"
    )
