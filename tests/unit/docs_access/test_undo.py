from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docs_access.requests import needs_confirmation
from docs_access.undo import (
    UndoTarget,
    WriteRecord,
    parse_write_record,
    pick_history_entry,
    plan_undo,
)
from shared.result import Err, Ok


def write(
    write_id: str, before: int, after: int, *, doc: str = "d1", undoes: str = ""
) -> WriteRecord:
    return WriteRecord(
        write_id=write_id,
        doc=doc,
        document_id=doc,
        before_revision=before,
        after_revision=after,
        undoes=undoes,
    )


def test_the_latest_write_is_undone_to_its_before_revision() -> None:
    records = [write("w2", 5, 6), write("w1", 3, 4)]

    assert plan_undo(records) == Ok(
        UndoTarget(write_id="w2", doc="d1", restore_revision=5, expected_current=6)
    )


def test_a_second_undo_steps_back_past_the_first_undo() -> None:
    records = [write("u1", 6, 7, undoes="w2"), write("w2", 5, 6), write("w1", 3, 4)]

    assert plan_undo(records) == Ok(
        UndoTarget(write_id="w1", doc="d1", restore_revision=3, expected_current=7)
    )


def test_everything_undone_leaves_nothing_to_undo() -> None:
    records = [write("u1", 4, 5, undoes="w1"), write("w1", 3, 4)]

    result = plan_undo(records)

    assert isinstance(result, Err)
    assert result.code == "docs.nothing_to_undo"


def test_no_writes_leaves_nothing_to_undo() -> None:
    assert isinstance(plan_undo([]), Err)


def test_without_a_doc_only_the_latest_written_document_is_considered() -> None:
    records = [
        write("u1", 4, 5, doc="d2", undoes="w3"),
        write("w3", 3, 4, doc="d2"),
        write("w1", 1, 2),
    ]

    assert isinstance(plan_undo(records), Err)


def test_a_named_doc_skips_other_documents() -> None:
    records = [write("w3", 3, 4, doc="d2"), write("w1", 1, 2)]

    target = plan_undo(records, frozenset({"d1"}))

    assert target == Ok(UndoTarget(write_id="w1", doc="d1", restore_revision=1, expected_current=2))


def test_a_doc_matches_by_document_id_too() -> None:
    record = WriteRecord(
        write_id="w1", doc="wikcnX", document_id="doxcnA", before_revision=1, after_revision=2
    )

    assert isinstance(plan_undo([record], frozenset({"doxcnA"})), Ok)
    assert isinstance(plan_undo([record], frozenset({"other"})), Err)


@given(st.lists(st.integers(min_value=1, max_value=5), min_size=1, max_size=8), st.data())
def test_undoing_k_of_n_writes_targets_write_n_minus_k(
    steps: list[int], data: st.DataObject
) -> None:
    revisions = [0]
    for step in steps:
        revisions.append(revisions[-1] + step)
    writes = [write(f"w{i}", revisions[i], revisions[i + 1]) for i in range(len(steps))]
    undo_count = data.draw(st.integers(min_value=0, max_value=len(writes) - 1))
    history = list(reversed(writes))
    current = revisions[-1]
    for k in range(undo_count):
        undone = writes[len(writes) - 1 - k]
        history.insert(0, write(f"u{k}", current, current + 1, undoes=undone.write_id))
        current += 1

    target = plan_undo(history)

    expected = writes[len(writes) - 1 - undo_count]
    assert target == Ok(
        UndoTarget(
            write_id=expected.write_id,
            doc="d1",
            restore_revision=expected.before_revision,
            expected_current=current,
        )
    )


def test_a_record_round_trips_through_json() -> None:
    record = write("w1", 3, 4, undoes="w0")

    assert parse_write_record(record.as_json()) == record


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"doc": "d", "before_revision": 1, "after_revision": 2},
        {"write_id": "w", "before_revision": 1, "after_revision": 2},
        {"write_id": "w", "doc": "d", "before_revision": True, "after_revision": 2},
        {"write_id": "w", "doc": "d", "before_revision": -1, "after_revision": 2},
        {"write_id": "w", "doc": "d", "before_revision": 1, "after_revision": "2"},
        {"write_id": "", "doc": "d", "before_revision": 1, "after_revision": 2},
    ],
)
def test_malformed_records_are_ignored(raw: object) -> None:
    assert parse_write_record(raw) is None


def test_missing_optional_fields_default_to_empty() -> None:
    raw = {"write_id": "w", "doc": "d", "before_revision": 0, "after_revision": 2, "undoes": 3}

    assert parse_write_record(raw) == WriteRecord(
        write_id="w", doc="d", document_id="", before_revision=0, after_revision=2
    )


def test_the_latest_history_entry_of_the_revision_is_picked() -> None:
    entries = [
        {"revision_id": 5, "history_version_id": "11", "edit_time": "2026-12-12T10:00:00Z"},
        {"revision_id": 5, "history_version_id": "12", "edit_time": "2026-12-12T11:00:00Z"},
        {"revision_id": 6, "history_version_id": "13", "edit_time": "2026-12-12T12:00:00Z"},
        {"revision_id": 5, "history_version_id": "", "edit_time": "2026-12-12T13:00:00Z"},
        "junk",
    ]

    entry = pick_history_entry(entries, 5)

    assert entry is not None
    assert entry["history_version_id"] == "12"
    assert pick_history_entry(entries, 7) is None


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "confirm"),
    [
        ("edit_doc", {"doc": "d", "command": "overwrite", "content": "x"}, True),
        ("edit_doc", {"doc": "d", "command": "block_delete", "block_id": "b"}, True),
        ("edit_doc", {"doc": "d", "command": "append", "content": "x"}, False),
        (
            "edit_doc",
            {"doc": "d", "command": "block_replace", "block_id": "b", "content": "x"},
            False,
        ),
        (
            "edit_doc",
            {"doc": "d", "command": "block_insert_after", "block_id": "b", "content": "x"},
            False,
        ),
        ("edit_doc", {"doc": "d", "command": "str_replace", "pattern": "a"}, False),
        (
            "edit_doc",
            {"doc": "d", "command": "block_move_after", "block_id": "b", "src_block_ids": "c"},
            False,
        ),
        ("edit_doc", {"doc": "d", "command": "Overwrite", "content": "x"}, True),
        ("edit_doc", {"doc": "d", "command": " overwrite ", "content": "x"}, True),
        ("edit_doc", {"command": "append", "content": "x"}, True),
        ("undo_doc_edit", {}, False),
        ("doc_diagram", {"doc": "d"}, False),
        ("doc_diagram", {"whiteboard_token": "wb"}, True),
        ("doc_revert", {"doc": "d", "history_version_id": "1"}, True),
        ("create_doc", {}, True),
        ("rename_doc", {}, True),
    ],
)
def test_only_destructive_writes_need_confirmation(
    tool_name: str, tool_input: dict[str, object], confirm: bool
) -> None:
    assert needs_confirmation(tool_name, tool_input) is confirm
