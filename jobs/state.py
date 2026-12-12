from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA = "CREATE TABLE IF NOT EXISTS job_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
SELECT_VALUE = "SELECT value FROM job_state WHERE key = ?"
UPSERT_VALUE = "INSERT OR REPLACE INTO job_state (key, value) VALUES (?, ?)"


class SqliteStateStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock:
            self._connection.execute(SCHEMA)

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._connection.execute(SELECT_VALUE, (key,)).fetchone()
        return str(row[0]) if row else None

    def set(self, key: str, value: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(UPSERT_VALUE, (key, value))
