"""A fake :class:`~eifi1_server_kit.tours.TourProgressStore` for the kit's and the apps' tests,
and the port's contract suite.

No FastAPI, no database: the rows in a dict per account, and every read and write logged,
so a test sees which account was read and that a refusal wrote nothing.
:func:`check_tour_progress_store` (0.34) holds any store to the port — the fake, the kit's
:class:`~eifi1_server_kit.tours.sql.SqlTourProgressStore`, an app's own.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import UTC, datetime

from eifi1_server_kit.sync.merge import as_utc
from eifi1_server_kit.tours.ports import TourProgressStore

__all__ = ["InMemoryTourProgressStore", "check_tour_progress_store"]


class InMemoryTourProgressStore:
    """``tour_completions`` in memory: ``rows[user_id][tour_id] = completed_at`` (``None``:
    no date). ``reads`` lists each account read, ``writes`` each write's
    ``(user_id, upserts, deletes)``. Nothing to commit."""

    def __init__(self, rows: Mapping[int, Mapping[str, datetime | None]] | None = None) -> None:
        self.rows: dict[int, dict[str, datetime | None]] = {
            user_id: dict(completions) for user_id, completions in (rows or {}).items()
        }
        self.reads: list[int] = []
        self.writes: list[tuple[int, dict[str, datetime | None], tuple[str, ...]]] = []

    async def completions(self, user_id: int) -> Mapping[str, datetime | None]:
        self.reads.append(user_id)
        return dict(self.rows.get(user_id, {}))

    async def write(self, user_id: int, upserts: Mapping[str, datetime | None], deletes: Collection[str]) -> None:
        self.writes.append((user_id, dict(upserts), tuple(deletes)))
        mine = self.rows.setdefault(user_id, {})
        for tour_id in deletes:
            mine.pop(tour_id, None)
        mine.update(upserts)


def _check(condition: bool, promise: str) -> None:
    if not condition:
        raise AssertionError(f"TourProgressStore: {promise}")


def _instants(rows: Mapping[str, datetime | None]) -> dict[str, datetime | None]:
    """Rows compared as instants: a store over ``timestamp without time zone`` answers naive UTC."""
    return {tour_id: None if at is None else as_utc(at) for tour_id, at in rows.items()}


async def check_tour_progress_store(store: TourProgressStore, *, user_id: int, other_user_id: int) -> None:
    """Does the app's tour progress store keep the port's promises? Raises
    :class:`AssertionError` naming the first that fails (0.34).

    ``user_id`` and ``other_user_id`` are two different existing accounts with no tour rows
    yet. The check writes, overwrites and deletes rows of both, and leaves each with one."""
    if user_id == other_user_id:
        raise ValueError("check_tour_progress_store needs two different accounts")
    first = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    later = datetime(2026, 10, 2, 9, 30, tzinfo=UTC)

    _check(dict(await store.completions(user_id)) == {}, "completions: an account with no rows answers {}")
    await store.write(user_id, {"intro": first, "dated_never": None}, ())
    await store.write(other_user_id, {"intro": later}, ())
    _check(
        _instants(await store.completions(user_id)) == {"intro": first, "dated_never": None},
        "write: each upsert is a row, None kept as no date",
    )
    await store.write(user_id, {"intro": later, "settings": first}, ())
    _check(
        _instants(await store.completions(user_id)) == {"intro": later, "dated_never": None, "settings": first},
        "write: an upsert overwrites the row of the same tour",
    )
    await store.write(user_id, {}, ("dated_never", "intro", "never_there"))
    _check(
        _instants(await store.completions(user_id)) == {"settings": first},
        "write: each delete removes its row, an id with none is a no-op",
    )
    _check(
        _instants(await store.completions(other_user_id)) == {"intro": later},
        "write: another account's rows are untouched",
    )
