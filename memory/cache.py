from __future__ import annotations

import sqlite3
import time

from memory.store import _db_lock, _get_db

_CACHEABLE_TOOLS = {
    "web_search": lambda inp: f"web_search:{inp.get('query', '')}",
    "web_read": lambda inp: f"web_read:{inp.get('url', '')}",
    "web_research": lambda inp: f"web_research:{inp.get('query', '')}",
    "read_doc": lambda inp: f"read_doc:{inp.get('doc', '')}",
    "read_sheet": lambda inp: f"read_sheet:{inp.get('sheet', '')}",
    "read_table": lambda inp: f"read_table:{inp.get('app_token', '')}:{inp.get('table_id', '')}",
}


def build_cache_key(tool_name: str, tool_input: dict) -> str | None:
    """Build a cache key for the given tool call, or None if not cacheable."""
    builder = _CACHEABLE_TOOLS.get(tool_name)
    if not builder:
        return None
    key = builder(tool_input)
    # Don't cache if key has no meaningful content
    if key == f"{tool_name}:" or key.endswith("::"):
        return None
    return key


def get_cache(key: str, session_id: str) -> str | None:
    """Get cached tool result for this session. Returns None on miss."""
    try:
        with _db_lock:
            db = _get_db()
            row = db.execute(
                "SELECT value FROM cache WHERE key = ? AND session_id = ?",
                (key, session_id),
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE cache SET hit_count = hit_count + 1 WHERE key = ? AND session_id = ?",
                    (key, session_id),
                )
                db.commit()
                return row[0]
    except sqlite3.DatabaseError:
        pass
    return None


def set_cache(key: str, value: str, session_id: str):
    """Store a tool result in the session cache."""
    now = int(time.time())
    try:
        with _db_lock:
            db = _get_db()
            db.execute(
                "INSERT OR REPLACE INTO cache (key, value, session_id, created_at, hit_count) "
                "VALUES (?, ?, ?, ?, 0)",
                (key, value, session_id, now),
            )
            db.commit()
    except sqlite3.DatabaseError:
        pass


def clear_session_cache(session_id: str):
    """Clear cache entries for a closed session."""
    try:
        with _db_lock:
            db = _get_db()
            db.execute("DELETE FROM cache WHERE session_id = ?", (session_id,))
            db.commit()
    except sqlite3.DatabaseError:
        pass
