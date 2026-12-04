"""Encryption at rest (0.34, round C of the kit inventory): a key ring with ids and rotation.

Kurvenschmiede's ``infrastructure/encryption.py``, ``domain/models/encrypted.py`` and
``reencrypt.py`` are the base (Marcel's decision of 2026-12-01), with kastlan's one derived key
(``infrastructure/at_rest.py``) and the seal (:mod:`eifi1_server_kit.auth.seal`, keksdose's
``secret_box``) as the formats an app moves onto it from. What it protects is the database's
CONTENT against somebody who has the database and not the application — a dump on a laptop, a
backup in a bucket, a restored snapshot; not a compromised application server, which holds the
keys. What the database must compare (ids, keys, timestamps, statuses, addresses it looks up)
stays readable; what a person wrote is ciphertext.

* :class:`KeyRing` — AES-256-GCM under keys with ids, the first sealing, every one opening; the
  value names its key, the context (``table.column``) is bound into it. :func:`parse_key_ring`
  reads ``kid:base64key[,kid:base64key…]``; :func:`generate_key`, :func:`new_key_entry`,
  :func:`key_id_of`, :meth:`KeyRing.keyed_digest`.
* The setting and the startup gate — :class:`AtRestSettings` (``data_keys``),
  :func:`key_ring_spec` (the development ring on a laptop only), :func:`key_ring_problems` (for
  :func:`~eifi1_server_kit.settings.check_startup`: a deployment on a shipped key does not
  start), :func:`key_ring_is_shipped` (evidence of a local database).
* The ways onto it (:mod:`eifi1_server_kit.at_rest.formats`) — :class:`PrefixedAesGcm` and
  :func:`derive_key` (kastlan's ``enc1:`` and ``KENC1``), :class:`SecretBoxFormat` (the seal's
  ``enc:v1:``), :class:`RingSeal` (the ring as the account layer's ``SecretSeal``; with
  ``writes="secret_box"`` the release that reads both and still writes ``enc:v1:``).
* With the ``sql`` extra: the column types (:mod:`eifi1_server_kit.at_rest.sql`) and the
  rotation job, its status and its command line (:mod:`eifi1_server_kit.at_rest.rotation`).

Needs the ``seal`` extra (pyca's ``cryptography``) to seal or open, imported then.
"""

from eifi1_server_kit.at_rest.formats import PrefixedAesGcm, RingSeal, SecretBoxFormat, derive_key
from eifi1_server_kit.at_rest.ring import (
    DEFAULT_DIGEST_LABEL,
    ENVELOPE_VERSION,
    KEY_BYTES,
    KEY_ID_PATTERN,
    TEXT_PREFIX,
    Context,
    DecryptionError,
    KeyRing,
    KeyRingError,
    LegacyFormat,
    RingSource,
    SealWrites,
    Stored,
    generate_key,
    key_id_of,
    new_key_entry,
    parse_key_ring,
    resolve_ring,
)
from eifi1_server_kit.at_rest.settings import AtRestSettings, key_ring_is_shipped, key_ring_problems, key_ring_spec

__all__ = [
    "DEFAULT_DIGEST_LABEL",
    "ENVELOPE_VERSION",
    "KEY_BYTES",
    "KEY_ID_PATTERN",
    "TEXT_PREFIX",
    "AtRestSettings",
    "Context",
    "DecryptionError",
    "KeyRing",
    "KeyRingError",
    "LegacyFormat",
    "PrefixedAesGcm",
    "RingSeal",
    "RingSource",
    "SealWrites",
    "SecretBoxFormat",
    "Stored",
    "derive_key",
    "generate_key",
    "key_id_of",
    "key_ring_is_shipped",
    "key_ring_problems",
    "key_ring_spec",
    "new_key_entry",
    "parse_key_ring",
    "resolve_ring",
]
