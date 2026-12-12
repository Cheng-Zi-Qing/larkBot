from __future__ import annotations

from pathlib import Path

from jobs.history import SqliteRunHistory
from jobs.state import SqliteStateStore


def test_unknown_keys_read_as_none(tmp_path: Path) -> None:
    assert SqliteStateStore(tmp_path / "jobs.db").get("missing") is None


def test_values_can_be_overwritten(tmp_path: Path) -> None:
    store = SqliteStateStore(tmp_path / "jobs.db")
    store.set("key", "one")
    store.set("key", "two")

    assert store.get("key") == "two"


def test_values_survive_reopening_and_share_the_file_with_history(tmp_path: Path) -> None:

    SqliteRunHistory(tmp_path / "jobs.db")
    SqliteStateStore(tmp_path / "jobs.db").set("key", "kept")

    assert SqliteStateStore(tmp_path / "jobs.db").get("key") == "kept"
