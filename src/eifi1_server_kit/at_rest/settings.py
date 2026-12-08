"""The key ring's setting, and what the startup gate asks of it.

Kurvenschmiede ``infrastructure/settings.py`` (``data_keys``, ``effective_data_keys``,
``data_keys_are_default``), ``main.verify_deployment`` and ``local_run.is_local_database``. The
rule: **a laptop may run on the repository's development ring, a deployment never** — a value
sealed under a key that is in the repository is readable by anybody with the code and a copy of
the dump. What follows from a problem is :func:`~eifi1_server_kit.settings.check_startup`'s:
refused on a deployment, a warning on a laptop::

    problems = [
        *key_ring_problems(
            settings.data_keys,
            name="KURVENSCHMIEDE_DATA_KEYS",
            shipped=(DEV_DATA_KEYS, f"suite:{TEST_DATA_KEY}"),
            distinct_from={"KURVENSCHMIEDE_JWT_SECRET": settings.jwt_secret},
        ),
        ...
    ]
    check_startup(problems, deployed=deployed)
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

from eifi1_server_kit.at_rest.ring import KeyRing, KeyRingError, _entries, _plain, parse_key_ring
from eifi1_server_kit.settings import PLACEHOLDER_SECRET

__all__ = ["AtRestSettings", "key_ring_is_shipped", "key_ring_problems", "key_ring_spec"]


class AtRestSettings(BaseModel):
    """The ring's setting, for the app's settings to INHERIT, so each reads its own variable
    (``KURVENSCHMIEDE_DATA_KEYS``, ``KASTLAN_DATA_KEYS``)::

        class Settings(BaseSettings, DatabaseSettings, AtRestSettings):
            model_config = SettingsConfigDict(env_prefix="KURVENSCHMIEDE_")
    """

    model_config = ConfigDict(from_attributes=True)

    #: ``kid:base64key[,kid:base64key…]``, the sealing key first
    #: (:func:`~eifi1_server_kit.at_rest.parse_key_ring`): Secret Manager on a deployment, never a
    #: deploy literal. Unset on a laptop, :func:`key_ring_spec` answers the development ring. A new
    #: key goes on AFTER the current one, and first only a deploy later
    #: (:mod:`~eifi1_server_kit.at_rest.rotation`): every instance must open it before one seals
    #: with it.
    data_keys: SecretStr | None = None


def key_ring_spec(configured: str | SecretStr | None, *, development: str, deployed: bool) -> str:
    """The ring this instance seals with: the setting, or — on a laptop only — the repository's
    development ring (Kurvenschmiede's ``effective_data_keys``); ``""`` on a deployment with
    nothing set, which :func:`key_ring_problems` refuses before anything reads a row.

    The development ring is fixed rather than made up at boot: a developer's database outlives a
    process, and a key generated per start would leave yesterday's rows unreadable today. It
    keeps the code path one — every sealed column is ciphertext on a laptop too — and protects
    nothing, which the startup gate says.
    """
    text = _plain(configured).strip()
    if text:
        return text
    return "" if deployed else development


def _shipped_ring(shipped: Iterable[str]) -> KeyRing | None:
    """Every key of the shipped ring specs on one ring (one spec alone is one too)."""
    keys: list[bytes] = []
    for spec in (shipped,) if isinstance(shipped, str) else shipped:
        keys += [key for _, _, key in _entries(spec, "a shipped ring") if key not in keys]
    return KeyRing(((f"s{index}", key) for index, key in enumerate(keys)), name="the shipped keys") if keys else None


def key_ring_problems(
    configured: str | SecretStr | None,
    *,
    name: str,
    shipped: Iterable[str] = (),
    distinct_from: Mapping[str, str | SecretStr | None] | None = None,
) -> list[str]:
    """What is wrong with the ring's setting, as sentences for the startup log; ``[]`` when
    nothing is. Hand them to :func:`~eifi1_server_kit.settings.check_startup`: a deployment
    refuses to start on any, a laptop warns.

    * **not set** (and nothing else is said) — on a laptop that is the development ring
      (:func:`key_ring_spec`), on a deployment a refusal;
    * **a placeholder** — :data:`~eifi1_server_kit.settings.PLACEHOLDER_SECRET` anywhere in it;
    * **unreadable** — the :class:`~eifi1_server_kit.at_rest.KeyRingError`'s sentence (an entry
      that is not ``kid:base64key``, a key not 32 bytes, an id or a key twice);
    * **a shipped key on it** — each id whose key is one of ``shipped``, the ring specs the
      repository holds (the development ring, the test suite's): Kurvenschmiede's
      ``data_keys_are_default``, now naming the id. ANY such key is one, not only a ring of them
      alone: a shipped key kept "for reading" still opens what it sealed for anybody;
    * **no random key** — fewer than 16 distinct bytes in its 32 (an example's zeros);
    * **the same as another secret** — a key whose text is one of ``distinct_from``'s values
      (kastlan's "the seal key is the JWT secret", for the ring: one secret for two jobs ties
      them, and whoever learns one holds both).

    ``name`` is the variable to fix; neither a key nor a part of one is ever in a sentence.
    """
    text = _plain(configured).strip()
    if not text:
        return [f"{name} is not set"]
    if PLACEHOLDER_SECRET.search(text):
        return [f"{name} is a placeholder, public in the repository"]
    try:
        ring = parse_key_ring(text, name=name)
    except KeyRingError as exc:
        return [str(exc)]
    problems: list[str] = []
    in_repository = _shipped_ring(shipped)
    if in_repository is not None:
        problems += [
            f"{name} holds the key {kid!r}, which is in the repository: what it seals is readable by anybody "
            "with the code and a copy of the database"
            for kid in ring.shares_keys_with(in_repository)
        ]
    problems += [f"{name}: the key {kid!r} is not random; generate one" for kid in ring.weak_key_ids()]
    for other, value in (distinct_from or {}).items():
        secret = _plain(value).strip()
        problems += [
            f"{name}: the key {kid!r} is the same as {other}; each must be its own"
            for kid, written, _ in _entries(text, name)
            if secret and written == secret
        ]
    return problems


def key_ring_is_shipped(spec: str | SecretStr | None, shipped: Iterable[str]) -> bool:
    """Does the ring hold ONLY keys the repository ships? Positive evidence of a local database
    beside its host (Kurvenschmiede's ``local_run.is_local_database``): a deployed database
    reached through a local proxy has a local host, but its rows are sealed under the
    deployment's own key, which a process must hold to read a row at all::

        local = database_is_local(settings.database_url) and key_ring_is_shipped(
            key_ring_spec(settings.data_keys, development=DEV_DATA_KEYS, deployed=False),
            (DEV_DATA_KEYS, f"suite:{TEST_DATA_KEY}"),
        )

    ``False`` for an empty or unreadable ring: no evidence is not evidence of local.
    """
    try:
        ring = parse_key_ring(spec)
    except KeyRingError:
        return False
    in_repository = _shipped_ring(shipped)
    return in_repository is not None and len(ring.shares_keys_with(in_repository)) == len(ring.key_ids)
