from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any

import config
from memory.cache import clear_session_cache
from memory.store import _TZ, _db_lock, _get_db, _reset_and_reconnect
from memory.summary import _compress_history, _run_summarization

_SESSION_TIMEOUT = config.SESSION_TIMEOUT_HOURS * 3600


TOOL_TAG_MAP = {
    "get_agenda": "calendar",
    "create_event": "calendar",
    "check_freebusy": "calendar",
    "create_doc": "docs",
    "read_doc": "docs",
    "search_docs": "docs",
    "send_message": "messaging",
    "reply_message": "messaging",
    "search_messages": "messaging",
    "get_chat_history": "messaging",
    "search_chats": "messaging",
    "read_table": "bitable",
    "write_table": "bitable",
    "query_table": "bitable",
    "read_sheet": "bitable",
    "get_my_tasks": "tasks",
    "create_task": "tasks",
    "search_tasks": "tasks",
    "search_mail": "mail",
    "search_user": "contacts",
    "search_meetings": "meeting",
    "web_search": "web_search",
    "web_read": "web_search",
    "web_research": "web_search",
}

_current_session_id: str | None = None
_session_start: int = 0
_session_base_tags: set[str] = set()


def _gen_session_id() -> str:
    now = datetime.now(_TZ)
    return f"sess_{now:%Y%m%d_%H%M}"


def _create_session() -> str:
    global _current_session_id, _session_start, _session_base_tags
    sid = _gen_session_id()
    now = int(time.time())
    with _db_lock:
        db = _get_db()
        db.execute(
            "INSERT OR REPLACE INTO sessions (session_id, start_time) VALUES (?, ?)",
            (sid, now),
        )
        db.commit()
    _current_session_id = sid
    _session_start = now
    _session_base_tags = set()
    return sid


def get_current_session_id() -> str:
    if _current_session_id is None:
        try:
            _recover_or_create()
        except sqlite3.DatabaseError:
            _reset_and_reconnect()
            _recover_or_create()
    return _current_session_id


def check_session_boundary() -> bool:
    global _current_session_id
    if _current_session_id is None:
        try:
            _recover_or_create()
        except sqlite3.DatabaseError:
            _reset_and_reconnect()
            _recover_or_create()
        return False

    now = int(time.time())
    if now - _session_start > _SESSION_TIMEOUT:
        try:
            _close_session(_current_session_id)
        except sqlite3.DatabaseError:
            _reset_and_reconnect()
        _create_session()
        return True
    return False


def _recover_or_create():
    with _db_lock:
        db = _get_db()
        row = db.execute(
            "SELECT session_id, start_time, base_tags FROM sessions "
            "WHERE end_time IS NULL ORDER BY start_time DESC LIMIT 1"
        ).fetchone()

    if row is None:
        _create_session()
        return

    global _current_session_id, _session_start, _session_base_tags
    sid, start, tags_json = row
    now = int(time.time())

    if now - start < _SESSION_TIMEOUT:
        _current_session_id = sid
        _session_start = start
        try:
            _session_base_tags = set(json.loads(tags_json)) if tags_json else set()
        except (json.JSONDecodeError, TypeError):
            _session_base_tags = set()
    else:
        try:
            _session_base_tags = set(json.loads(tags_json)) if tags_json else set()
        except (json.JSONDecodeError, TypeError):
            _session_base_tags = set()
        _close_session(sid)
        _create_session()


def _serialize_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks = []
        for item in content:
            if isinstance(item, dict):
                blocks.append(item)
            elif hasattr(item, "type"):
                block = {"type": item.type}
                if hasattr(item, "text"):
                    block["text"] = item.text
                if hasattr(item, "name"):
                    block["name"] = item.name
                if hasattr(item, "input"):
                    block["input"] = item.input
                if hasattr(item, "id"):
                    block["id"] = item.id
                blocks.append(block)
            else:
                blocks.append(str(item))
        return json.dumps(blocks, ensure_ascii=False)
    return json.dumps(content, ensure_ascii=False, default=str)


def persist_message(session_id: str, role: str, content: Any):
    serialized = _serialize_content(content)
    now = int(time.time())
    try:
        with _db_lock:
            db = _get_db()
            db.execute(
                "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, serialized, now),
            )
            db.execute(
                "UPDATE sessions SET message_count = message_count + 1 WHERE session_id = ?",
                (session_id,),
            )
            db.commit()
    except sqlite3.DatabaseError:
        _reset_and_reconnect()


def load_session_messages(session_id: str) -> list[dict]:
    try:
        with _db_lock:
            db = _get_db()
            rows = db.execute(
                "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
    except sqlite3.DatabaseError:
        _reset_and_reconnect()
        return []
    messages = []
    for role, content_str in rows:
        try:
            content = json.loads(content_str)
        except (json.JSONDecodeError, TypeError):
            content = content_str
        messages.append({"role": role, "content": content})
    return messages


def track_tool_call(tool_name: str):
    tag = TOOL_TAG_MAP.get(tool_name)
    if tag:
        _session_base_tags.add(tag)


def _close_session(session_id: str):
    clear_session_cache(session_id)
    messages = load_session_messages(session_id)
    now = int(time.time())
    base_tags_snapshot = set(_session_base_tags)

    if len(messages) < 4:
        with _db_lock:
            db = _get_db()
            db.execute(
                "UPDATE sessions SET end_time = ?, summary = ?, base_tags = ? WHERE session_id = ?",
                (
                    now,
                    "短对话",
                    json.dumps(sorted(base_tags_snapshot), ensure_ascii=False),
                    session_id,
                ),
            )
            db.commit()
        return

    compressed = _compress_history(messages)
    if not compressed.strip():
        with _db_lock:
            db = _get_db()
            db.execute(
                "UPDATE sessions SET end_time = ?, summary = ?, base_tags = ? WHERE session_id = ?",
                (
                    now,
                    "空对话",
                    json.dumps(sorted(base_tags_snapshot), ensure_ascii=False),
                    session_id,
                ),
            )
            db.commit()
        return

    threading.Thread(
        target=_run_summarization,
        args=(compressed, session_id, now, base_tags_snapshot),
        daemon=True,
    ).start()
