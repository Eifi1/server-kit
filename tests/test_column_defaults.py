"""No kit column mixin puts a default into the database that it does not need (0.34.1).

An app may decide every default in its model and none in the database (Kurvenschmiede since its
migration ``0025``, with a test over every revision), so a ``server_default`` on a kit column is a
migration that app must write and then undo by overriding the column. The kit's stores write every
value themselves; the database's default is kept only where a writer outside the kit relies on it.

Every public mixin of every kit module that declares columns is found here, mapped on a table of
its own, and its columns read: a new mixin is held to the rule without being listed.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType
from typing import Any, cast

from sqlalchemy import Integer, Table
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedColumn, declared_attr, mapped_column

import eifi1_server_kit

#: The database defaults a writer outside the kit needs, each with its reason.
NEEDED = {
    # keksdose's and kastlan's feedback loops write replies in raw SQL naming neither
    # (keksdose ``scripts/feedback-live-write.sh``): a reply, never a rework, and when.
    ("FeedbackReplyColumns", "kind"),
    ("FeedbackReplyColumns", "created_at"),
}


def _modules() -> list[ModuleType]:
    """Every kit module that declares columns (``*.sql``, ``sync.mixin``)."""
    names = [
        info.name
        for info in pkgutil.walk_packages(eifi1_server_kit.__path__, f"{eifi1_server_kit.__name__}.")
        if info.name.rsplit(".", 1)[-1] in {"sql", "mixin"}
    ]
    return [importlib.import_module(name) for name in names]


def _declares_columns(candidate: object) -> bool:
    return isinstance(candidate, type) and any(
        isinstance(value, (MappedColumn, declared_attr))
        for klass in candidate.__mro__
        for value in vars(klass).values()
    )


def _mixins() -> dict[str, type[Any]]:
    found: dict[str, type[Any]] = {}
    for module in _modules():
        for name in getattr(module, "__all__", ()):
            candidate = getattr(module, name)
            if _declares_columns(candidate):
                found[name] = candidate
    return found


def _mapped(name: str, mixin: type[Any], **attributes: Any) -> Table:
    """``mixin`` on a table of its own, in a registry of its own."""

    class Base(DeclarativeBase):
        pass

    model: Any = type(f"{name}Table", (mixin, Base), {"__tablename__": f"t_{name.lower()}", **attributes})
    return cast(Table, model.__table__)


def _table(name: str, mixin: type[Any]) -> Table:
    """``mixin`` on a table of its own, with an ``id`` key where it brings none."""
    try:
        return _mapped(name, mixin)
    except ArgumentError:  # no primary key of its own: columns for the app's table
        return _mapped(name, mixin, id=mapped_column(Integer, primary_key=True), __annotations__={"id": Mapped[int]})


def test_every_mixin_is_found() -> None:
    mixins = _mixins()
    # One of each kind, so the walk cannot quietly find nothing: plain columns, a key brought by
    # the mixin, foreign keys through declared_attr, and the sync mixin outside an ``sql`` module.
    assert {"AccountColumns", "LegalChangeMailColumns", "FeedbackReplyColumns", "SyncColumns"} <= set(mixins)
    assert len(mixins) >= 25
    assert {mixin for mixin, _ in NEEDED} <= set(mixins)


def test_no_mixin_puts_a_default_in_the_database_it_does_not_need() -> None:
    in_the_database = {
        (name, column.name)
        for name, mixin in _mixins().items()
        for column in _table(name, mixin).columns
        if column.server_default is not None or column.server_onupdate is not None
    }
    assert in_the_database == NEEDED
