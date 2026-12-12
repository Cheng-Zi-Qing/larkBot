from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import config
from docs_access.undo import WriteRecord, parse_write_record

AUDIT_FILES = "doc_audit.*.jsonl"
JOURNAL_DAYS = 30
WRITE_FIELD = "doc_write"


def _configured_log_dir() -> Path:
    return config.LOG_DIR


class WriteJournal:
    def __init__(self, *, log_dir: Callable[[], Path] = _configured_log_dir) -> None:
        self._log_dir = log_dir

    def newest_first(self) -> Iterator[WriteRecord]:
        files = sorted(self._log_dir().glob(AUDIT_FILES), reverse=True)[:JOURNAL_DAYS]
        for path in files:
            for line in reversed(path.read_text(encoding="utf-8").splitlines()):
                record = _write_of_audit_line(line)
                if record is not None:
                    yield record


def _write_of_audit_line(line: str) -> WriteRecord | None:
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(entry, dict) or entry.get("success") is not True:
        return None
    return parse_write_record(entry.get(WRITE_FIELD))
