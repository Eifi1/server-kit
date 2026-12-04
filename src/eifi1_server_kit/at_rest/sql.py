"""Columns that are ciphertext in the database and plain values in Python, the ``sql`` extra.

Kurvenschmiede ``domain/models/encrypted.py`` (``EncryptedText``, ``EncryptedJson``,
``EncryptedBytes``, the refused comparison) and kastlan ``infrastructure/at_rest.py``
(``EncryptedText`` on a ``text`` column). Three types for the three shapes content comes in,
each sealed by the app's :class:`~eifi1_server_kit.at_rest.KeyRing` on the way in and opened on
the way out, so services, schemas and PDFs see plain values:

* :class:`EncryptedText` — a title, a name, an IBAN; ``length`` keeps the old ``VARCHAR``'s
  bound, refused before it is sealed;
* :class:`EncryptedJson` — a JSON document, compact, ``NaN`` refused as JSONB refused it;
* :class:`EncryptedBytes` — raw bytes, a screenshot.

**Stored as** ``bytea`` (``stored_as="bytes"``, the default, Kurvenschmiede's) or ``text``
(``stored_as="text"``, kastlan's columns): the ring's two forms of one envelope.

**Each column names itself**: ``EncryptedText("projects.name", 160, ring=active_ring)``. The
``table.column`` is the associated data, so a ciphertext copied into another column fails to
open. Spelt at the declaration rather than worked out from the column, because a type is
attached late and sometimes twice, and a context that could silently become another column's is
the failure the associated data is there to catch.

**The ring** is the app's, given to every column: the ring itself, or a function answering the
ring configured now (the app caches the parse). Bind it once in the models' module::

    from functools import partial
    from eifi1_server_kit.at_rest import sql as at_rest

    EncryptedText = partial(at_rest.EncryptedText, ring=active_ring)

**An encrypted column cannot be compared in SQL, and says so.** The ciphertext is randomised, so
``WHERE title = 'B7'`` would match nothing, every time, and ``ORDER BY title`` sort by noise.
Every operator but ``IS [NOT] NULL`` (and ``== None``) raises
:class:`EncryptedColumnComparisonError` where the query is written. What it cannot see is a bare
``order_by(Model.title)``, which is no operator at all: a list test asserting an order catches it.

:func:`sealed_columns` is every such column of a ``MetaData``, for the rotation
(:mod:`eifi1_server_kit.at_rest.rotation`); :func:`alembic_render_item` writes them into a
migration as their storage type.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from eifi1_server_kit.at_rest.ring import Context, RingSource, SealWrites, _check_writes, resolve_ring

try:
    from sqlalchemy import LargeBinary, MetaData, Table, Text
    from sqlalchemy.engine import Dialect
    from sqlalchemy.sql import operators
    from sqlalchemy.sql.elements import ColumnClause, ColumnElement
    from sqlalchemy.types import TypeDecorator, TypeEngine
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.at_rest.sql needs SQLAlchemy: install the kit with its sql extra, eifi1-server-kit[sql]."
    ) from exc

__all__ = [
    "ColumnContext",
    "EncryptedBytes",
    "EncryptedColumnComparisonError",
    "EncryptedJson",
    "EncryptedText",
    "EncryptedType",
    "SealedColumn",
    "StoredAs",
    "alembic_render_item",
    "sealed_columns",
]

#: ``"bytes"`` — a ``bytea`` column, the ring's bytes form; ``"text"`` — a ``text`` column, its
#: text form (``ring:v1:<kid>:…``).
type StoredAs = Literal["bytes", "text"]

_T = TypeVar("_T")

_NULL_CHECKS = frozenset({operators.is_, operators.is_not})
_EQUALITY = frozenset({operators.eq, operators.ne})


class EncryptedColumnComparisonError(TypeError):
    """SQL asked to compare, order or search a column whose stored bytes are ciphertext."""


class _RefusingComparator(TypeDecorator.Comparator[Any]):
    """Kurvenschmiede's: only whether the column holds a value."""

    def operate(self, op: Any, *other: Any, **kwargs: Any) -> ColumnElement[Any]:
        if op in _NULL_CHECKS or (op in _EQUALITY and all(item is None for item in other)):
            return super().operate(op, *other, **kwargs)
        # Column against column is the ORM's own bookkeeping, not a query: an UPDATE's session
        # synchronisation asks ``column == column`` and reads the answer's truth in Python only.
        if op in _EQUALITY and other and all(isinstance(item, ColumnClause) for item in other):
            return super().operate(op, *other, **kwargs)
        raise EncryptedColumnComparisonError(
            f"{self.expr} is encrypted at rest; the database cannot compare, order or search it. "
            "Do that in Python on the rows the query returns."
        )

    def reverse_operate(self, op: Any, other: Any, **kwargs: Any) -> ColumnElement[Any]:
        return self.operate(op, other, **kwargs)


class EncryptedType(TypeDecorator[_T]):
    """The three types' base: what :func:`sealed_columns` looks for. ``context``, ``ring`` and
    ``stored_as`` as the module says; a subclass says how its value becomes bytes."""

    impl: TypeEngine[Any] | type[TypeEngine[Any]] = LargeBinary
    cache_ok = True
    comparator_factory = _RefusingComparator

    def __init__(self, context: str, *, ring: RingSource, stored_as: StoredAs = "bytes") -> None:
        super().__init__()
        if stored_as not in ("bytes", "text"):
            raise ValueError(f"stored_as is 'bytes' or 'text', not {stored_as!r}")
        if stored_as == "text":
            self.impl = Text()
        self.context = context
        self.ring = ring
        self.stored_as: StoredAs = stored_as

    @property
    def _static_cache_key(self) -> tuple[Any, ...]:  # ty: ignore[incompatible-property-override] — as SQLAlchemy's own
        """Every setting that changes the SQL's processing: SQLAlchemy's own key reads only the
        positional arguments, and two columns of one context but another ring or storage must
        never share a compiled statement's bind processors."""
        return (self.__class__, self.context, getattr(self, "length", None), self.ring, self.stored_as)

    def _encode(self, value: Any) -> bytes:  # pragma: no cover - every subclass overrides it
        raise NotImplementedError

    def _decode(self, data: bytes) -> _T:  # pragma: no cover - every subclass overrides it
        raise NotImplementedError

    def process_bind_param(self, value: Any, dialect: Dialect) -> bytes | str | None:
        if value is None:
            return None
        ring = resolve_ring(self.ring)
        plain = self._encode(value)
        return ring.seal_text(plain, self.context) if self.stored_as == "text" else ring.seal(plain, self.context)

    def process_result_value(self, value: Any, dialect: Dialect) -> _T | None:
        if value is None:
            return None
        return self._decode(resolve_ring(self.ring).open(value, self.context))


class EncryptedText(EncryptedType[str]):
    """A string. ``length`` is the old ``VARCHAR``'s bound in characters, refused with a
    ``ValueError`` before sealing (a ``bytea`` has none, and a write past the schemas — the seed,
    a script — should still meet one)."""

    cache_ok = True

    def __init__(
        self, context: str, length: int | None = None, *, ring: RingSource, stored_as: StoredAs = "bytes"
    ) -> None:
        super().__init__(context, ring=ring, stored_as=stored_as)
        self.length = length

    def _encode(self, value: Any) -> bytes:
        if not isinstance(value, str):
            raise TypeError(f"{self.context} holds text, not {type(value).__name__}")
        if self.length is not None and len(value) > self.length:
            raise ValueError(f"{self.context} holds at most {self.length} characters; this is {len(value)}")
        return value.encode("utf-8")

    def _decode(self, data: bytes) -> str:
        return data.decode("utf-8")


class EncryptedJson(EncryptedType[Any]):
    """A JSON document, compact and with ``allow_nan=False`` — what JSONB did to the same
    values: PostgreSQL refused ``NaN`` and ``Infinity`` there, and the browser's ``JSON.parse``
    cannot read them back. Key order is kept as written (JSONB sorted it)."""

    cache_ok = True

    def _encode(self, value: Any) -> bytes:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")

    def _decode(self, data: bytes) -> Any:
        return json.loads(data.decode("utf-8"))


class EncryptedBytes(EncryptedType[bytes]):
    """Raw bytes — a screenshot on a feedback report."""

    cache_ok = True

    def _encode(self, value: Any) -> bytes:
        if not isinstance(value, bytes | bytearray | memoryview):
            raise TypeError(f"{self.context} holds bytes, not {type(value).__name__}")
        return bytes(value)

    def _decode(self, data: bytes) -> bytes:
        return data


#: A column's context, or a function of the row's primary key (a tuple, in the key's column
#: order) answering it: the seal's ``totp_secret_aad(user_id)`` binds a value to its row.
type ColumnContext = Context | Callable[[tuple[Any, ...]], Context]


@dataclass(frozen=True)
class SealedColumn:
    """A column whose values the ring sealed, for the rotation: the ``table``, the ``column``'s
    name, the ``context`` each value is bound to, how it is stored, and what its seal ``writes``.
    :func:`sealed_columns` finds the typed ones; one sealed through
    :class:`~eifi1_server_kit.at_rest.formats.RingSeal` (the TOTP secret) is built by the seal,
    which knows what it writes::

        totp_seal.column(User.__table__, "totp_secret", context=lambda key: totp_secret_aad(key[0]))

    ``writes`` (0.35, :data:`~eifi1_server_kit.at_rest.SealWrites`): ``"secret_box"`` is a
    column whose seal still writes the box's ``enc:v1:`` (release N of the move onto the ring),
    which the rotation holds back — re-sealed in ``ring:v1:``, its values would be lost to a
    rollback to the release before. The table needs a primary key: the rotation pages by it and
    writes back by it.
    """

    table: Table
    column: str
    context: ColumnContext
    stored_as: StoredAs = "bytes"
    writes: SealWrites = "ring"

    def __post_init__(self) -> None:
        if self.column not in self.table.c:
            raise ValueError(f"{self.table.name} has no column {self.column!r}")
        if not self.table.primary_key.columns:
            raise ValueError(f"{self.table.name} has no primary key: the rotation pages and writes back by it")
        if self.stored_as not in ("bytes", "text"):
            raise ValueError(f"stored_as is 'bytes' or 'text', not {self.stored_as!r}")
        _check_writes(self.writes)

    @property
    def label(self) -> str:
        """``table.column``, for a report."""
        return f"{self.table.name}.{self.column}"

    def context_for(self, key: tuple[Any, ...]) -> Context:
        """The context of the row whose primary key is ``key``."""
        return self.context if isinstance(self.context, str | bytes) else self.context(key)


def sealed_columns(metadata: MetaData) -> list[SealedColumn]:
    """Every column of ``metadata`` whose type is one of this module's, with the context it is
    sealed against, ordered by table and column (Kurvenschmiede's ``reencrypt.sealed_columns``):
    a column encrypted later is rotated without anybody remembering to tell the rotation.

    The tables are walked as declared, not in dependency order (0.35.1): the answer is sorted
    by name anyway, and ``sorted_tables`` warns ("Cannot correctly sort tables") on a schema
    whose foreign keys form a cycle — keksdose's budgets and users."""
    found = [
        SealedColumn(table, column.name, column.type.context, column.type.stored_as)
        for table in metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, EncryptedType)
    ]
    return sorted(found, key=lambda entry: (entry.table.name, entry.column))


def alembic_render_item(type_: str, obj: object, autogen_context: Any) -> str | Literal[False]:
    """Alembic's ``render_item`` hook: an encrypted column is written as what the database holds,
    ``sa.LargeBinary()`` or ``sa.Text()``; everything else is left to Alembic (``False``). Beside
    :func:`eifi1_server_kit.auth.sql.alembic_render_item`::

        def render_item(type_, obj, autogen_context):
            return auth_sql.alembic_render_item(type_, obj, autogen_context) or at_rest_sql.alembic_render_item(
                type_, obj, autogen_context
            )

    A revision that imported the type would tie a file describing the schema as it WAS to the
    kit's code as it is; the sealing is Python's, the column is plain ``bytea`` or ``text``."""
    if type_ == "type" and isinstance(obj, EncryptedType):
        prefix = autogen_context.opts.get("sqlalchemy_module_prefix", "sa.") or ""
        return f"{prefix}{'Text' if obj.stored_as == 'text' else 'LargeBinary'}()"
    return False
