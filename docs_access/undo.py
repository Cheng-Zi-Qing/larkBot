from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from shared.result import Err, Ok, Result

NOTHING_TO_UNDO = "docs.nothing_to_undo"
REVERT_DONE = "done"
REVERT_RUNNING = "running"


@dataclass(frozen=True)
class WriteRecord:
    write_id: str
    doc: str
    document_id: str
    before_revision: int
    after_revision: int
    undoes: str = ""

    def keys(self) -> frozenset[str]:
        return frozenset({self.doc, self.document_id}) - {""}

    def as_json(self) -> dict[str, Any]:
        return {
            "write_id": self.write_id,
            "doc": self.doc,
            "document_id": self.document_id,
            "before_revision": self.before_revision,
            "after_revision": self.after_revision,
            "undoes": self.undoes,
        }


@dataclass(frozen=True)
class UndoTarget:
    write_id: str
    doc: str
    restore_revision: int
    expected_current: int


def parse_write_record(raw: object) -> WriteRecord | None:
    if not isinstance(raw, Mapping):
        return None
    write_id, doc = raw.get("write_id"), raw.get("doc")
    before, after = raw.get("before_revision"), raw.get("after_revision")
    if not (isinstance(write_id, str) and write_id and isinstance(doc, str) and doc):
        return None
    if not (_is_revision(before) and _is_revision(after)):
        return None
    document_id, undoes = raw.get("document_id"), raw.get("undoes")
    return WriteRecord(
        write_id=write_id,
        doc=doc,
        document_id=document_id if isinstance(document_id, str) else "",
        before_revision=int(str(before)),
        after_revision=int(str(after)),
        undoes=undoes if isinstance(undoes, str) else "",
    )


def _is_revision(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def plan_undo(
    newest_first: Iterable[WriteRecord], doc_keys: frozenset[str] = frozenset()
) -> Result[UndoTarget]:
    records = list(newest_first)
    if doc_keys:
        records = [record for record in records if record.keys() & doc_keys]
    elif records:
        latest_keys = records[0].keys()
        records = [record for record in records if record.keys() & latest_keys]
    if not records:
        return Err(NOTHING_TO_UNDO, "没有找到 bot 写过这篇文档的记录")
    undone: set[str] = set()
    for record in records:
        if record.undoes:
            undone.add(record.undoes)
        elif record.write_id not in undone:
            return Ok(
                UndoTarget(
                    write_id=record.write_id,
                    doc=record.doc,
                    restore_revision=record.before_revision,
                    expected_current=records[0].after_revision,
                )
            )
    return Err(NOTHING_TO_UNDO, "bot 对这篇文档的改动都已经撤销过了")


def pick_history_entry(entries: Sequence[object], revision: int) -> Mapping[str, Any] | None:
    matches = [
        entry
        for entry in entries
        if isinstance(entry, Mapping)
        and entry.get("revision_id") == revision
        and str(entry.get("history_version_id") or "")
    ]
    if not matches:
        return None
    return max(matches, key=lambda entry: str(entry.get("edit_time") or ""))
