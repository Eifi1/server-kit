"""The paged pull's cursor (keksdose's LP-3 fix) over rows in memory."""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from pydantic import BaseModel

from eifi1_server_kit.sync import (
    SYNC_PAGE_LIMIT,
    PageStart,
    SyncPageCursor,
    begin_page,
    cursor_at_start,
    cut_page,
    is_after,
    page_of,
    page_order,
)

ENTITIES = ("accounts", "transactions")


@dataclasses.dataclass(frozen=True)
class Row:
    id: str
    knowledge: int


def _rows() -> dict[str, list[Row]]:
    return {
        "accounts": [Row("a2", 3), Row("a1", 3), Row("a0", 1)],
        # One flush stamps many rows with ONE knowledge.
        "transactions": [Row(f"t{i}", 5) for i in range(5)] + [Row("t9", 9)],
    }


def _walk(rows: dict[str, list[Row]], *, last: int, server: int, limit: int) -> list[list[tuple[str, str]]]:
    pages: list[list[tuple[str, str]]] = []
    cursor: SyncPageCursor | None = None
    while True:
        page, cursor = page_of(
            rows, entities=ENTITIES, cursor=cursor, last_knowledge=last, server_knowledge=server, limit=limit
        )
        pages.append([(entity, row.id) for entity, row in page])
        if cursor is None:
            return pages


def test_the_walk_cuts_inside_a_knowledge_value_without_losing_rows() -> None:
    pages = _walk(_rows(), last=0, server=9, limit=2)
    flat = [pair for page in pages for pair in page]
    assert flat == [
        ("accounts", "a0"),
        ("accounts", "a1"),
        ("accounts", "a2"),
        *[("transactions", f"t{i}") for i in range(5)],
        ("transactions", "t9"),
    ]
    assert [len(page) for page in pages] == [2, 2, 2, 2, 1]


def test_the_window_is_pinned_and_last_knowledge_filters() -> None:
    """Rows above ``server_knowledge`` (written mid-walk) wait for the next sync."""
    pages = _walk(_rows(), last=1, server=5, limit=SYNC_PAGE_LIMIT)
    assert pages == [[("accounts", "a1"), ("accounts", "a2"), *[("transactions", f"t{i}") for i in range(5)]]]


def test_a_current_device_gets_nothing() -> None:
    assert page_of(_rows(), entities=ENTITIES, cursor=None, last_knowledge=9, server_knowledge=9) == ([], None)
    assert begin_page(None, entities=ENTITIES, last_knowledge=9, server_knowledge=9) is None


def test_a_page_full_on_an_entity_boundary_resumes_at_its_start() -> None:
    page, cursor = page_of(_rows(), entities=ENTITIES, cursor=None, last_knowledge=0, server_knowledge=9, limit=3)
    assert len(page) == 3 and cursor == SyncPageCursor(entity="transactions", window_end=9)
    assert cursor == cursor_at_start("transactions", 9)
    start = begin_page(cursor, entities=ENTITIES, last_knowledge=0, server_knowledge=99)
    assert start == PageStart(start_index=1, window_end=9)


def test_an_unknown_entity_restarts_the_walk_but_keeps_the_window() -> None:
    stale = SyncPageCursor(entity="gone", knowledge=4, id="x", window_end=7)
    assert begin_page(stale, entities=ENTITIES, last_knowledge=0, server_knowledge=99) == PageStart(0, 7)


def test_the_resume_point_applies_to_its_own_entity_only() -> None:
    cursor = SyncPageCursor(entity="transactions", knowledge=5, id="t2", window_end=9)
    start = begin_page(cursor, entities=ENTITIES, last_knowledge=0, server_knowledge=9)
    assert start is not None and start.resume == (5, "t2")
    assert start.resume_in(1) == (5, "t2") and start.resume_in(0) is None
    # An entity-start cursor carries no resume point.
    assert begin_page(
        SyncPageCursor(entity="transactions", knowledge=5, window_end=9),
        entities=ENTITIES,
        last_knowledge=0,
        server_knowledge=9,
    ) == PageStart(1, 9)


def test_ordering_and_after() -> None:
    assert page_order(5, "b") < page_order(5, "c") < page_order(6, "a")
    assert is_after(5, "c", (5, "b")) and is_after(6, "a", (5, "z"))
    assert not is_after(5, "b", (5, "b")) and not is_after(4, "z", (5, "a"))
    assert is_after(0, "a", None)


def test_cut_page_with_custom_accessors() -> None:
    rows = [(1, "x"), (2, "y"), (2, "z")]
    kept, cursor = cut_page(
        "photos", rows, remaining=2, window_end=2, knowledge_of=lambda r: r[0], id_of=lambda r: r[1]
    )
    assert kept == rows[:2] and cursor == SyncPageCursor(entity="photos", knowledge=2, id="y", window_end=2)
    assert cut_page("photos", rows, remaining=3, window_end=2, knowledge_of=lambda r: r[0]) == (rows, None)


def test_an_entity_without_rows_is_skipped() -> None:
    page, cursor = page_of(
        {"transactions": [Row("t1", 2)]}, entities=ENTITIES, cursor=None, last_knowledge=0, server_knowledge=2
    )
    assert [(e, r.id) for e, r in page] == [("transactions", "t1")] and cursor is None


class WireCursor(BaseModel):
    """An app's own cursor (keksdose's): the same four fields, the id a UUID."""

    entity: str
    knowledge: int | None = None
    id: uuid.UUID | None = None
    window_end: int


@dataclasses.dataclass(frozen=True)
class UuidRow:
    id: uuid.UUID
    knowledge: int


def _wire(**fields: Any) -> WireCursor:
    return WireCursor.model_validate(fields)


IDS = [uuid.UUID(int=n) for n in (0x30, 0x10, 0x20, 0xF0)]


def test_an_apps_cursor_is_read_by_its_shape_and_keeps_its_id_type() -> None:
    """0.38 (keksdose SB-14): begin_page reads any cursor of the four fields, and the resume
    point carries the id as the cursor does, a UUID here, never turned into text."""
    cursor = WireCursor(entity="transactions", knowledge=5, id=IDS[0], window_end=9)
    start = begin_page(cursor, entities=ENTITIES, last_knowledge=0, server_knowledge=9)
    assert start == PageStart(start_index=1, window_end=9, resume=(5, IDS[0]))
    resume = start.resume_in(1)
    assert resume is not None and isinstance(resume[1], uuid.UUID)


def test_a_uuid_resume_compares_as_the_rows_text_does() -> None:
    """is_after puts both sides through page_order: a UUID resume against a UUID or a text
    row id, with no TypeError, and in the order the hyphenated text sorts."""
    low, high = sorted(IDS[:2])
    assert is_after(5, high, (5, low)) and not is_after(5, low, (5, high))
    assert is_after(5, str(high), (5, low)) and not is_after(5, low, (5, low))
    assert page_order(5, low) < page_order(5, high)


def test_a_cursor_factory_gets_the_rows_id_as_it_is() -> None:
    rows = [UuidRow(IDS[1], 1), UuidRow(IDS[2], 2), UuidRow(IDS[0], 2)]
    seen: list[dict[str, Any]] = []

    def make(**fields: Any) -> WireCursor:
        seen.append(fields)
        return _wire(**fields)

    kept, cursor = cut_page("photos", rows, remaining=2, window_end=2, make_cursor=make)
    assert kept == rows[:2]
    assert cursor == WireCursor(entity="photos", knowledge=2, id=IDS[2], window_end=2)
    assert seen == [{"entity": "photos", "knowledge": 2, "id": IDS[2], "window_end": 2}]
    assert cursor_at_start("photos", 7, make_cursor=_wire) == WireCursor(entity="photos", window_end=7)
    # The default factory is the kit's cursor, the id as text.
    _, default = cut_page("photos", rows, remaining=2, window_end=2)
    assert default == SyncPageCursor(entity="photos", knowledge=2, id=str(IDS[2]), window_end=2)


def test_a_walk_with_an_apps_cursor_loses_and_repeats_nothing() -> None:
    rows = {"accounts": [UuidRow(i, 3) for i in IDS], "transactions": [UuidRow(i, 5) for i in IDS[:3]]}
    seen: list[tuple[str, uuid.UUID]] = []
    cursor: WireCursor | None = None
    pages = 0
    while True:
        page, cursor = page_of(
            rows,
            entities=ENTITIES,
            cursor=cursor,
            last_knowledge=0,
            server_knowledge=5,
            limit=2,
            make_cursor=_wire,
        )
        pages += 1
        seen.extend((entity, row.id) for entity, row in page)
        assert cursor is None or isinstance(cursor, WireCursor)
        if cursor is None:
            break
    expected = [("accounts", i) for i in sorted(IDS, key=str)] + [("transactions", i) for i in sorted(IDS[:3], key=str)]
    assert seen == expected and pages == 4
