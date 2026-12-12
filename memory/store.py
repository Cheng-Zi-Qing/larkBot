from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from datetime import timedelta, timezone
from pathlib import Path

import config
import logger

_TZ = timezone(timedelta(hours=8))

_db: sqlite3.Connection | None = None
_db_lock = threading.Lock()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    start_time    INTEGER NOT NULL,
    end_time      INTEGER,
    summary       TEXT,
    base_tags     TEXT,
    people        TEXT,
    topic         TEXT,
    action        TEXT,
    entity        TEXT,
    extra_tags    TEXT,
    message_count INTEGER DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
    summary, people, topic, action, entity, extra_tags,
    content=sessions, content_rowid=rowid
);

CREATE TRIGGER IF NOT EXISTS sessions_ai AFTER INSERT ON sessions BEGIN
    INSERT INTO sessions_fts(rowid, summary, people, topic, action, entity, extra_tags)
    VALUES (new.rowid, new.summary, new.people, new.topic, new.action, new.entity, new.extra_tags);
END;

CREATE TRIGGER IF NOT EXISTS sessions_au AFTER UPDATE ON sessions BEGIN
    DELETE FROM sessions_fts WHERE rowid=old.rowid;
    INSERT INTO sessions_fts(rowid, summary, people, topic, action, entity, extra_tags)
    VALUES (new.rowid, new.summary, new.people, new.topic, new.action, new.entity, new.extra_tags);
END;

CREATE TABLE IF NOT EXISTS facts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_text       TEXT NOT NULL,
    source_session  TEXT,
    created_at      INTEGER NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    fact_text, content=facts, content_rowid=id
);

CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, fact_text) VALUES (new.id, new.fact_text);
END;

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,
    content     TEXT NOT NULL,
    created_at  INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);

CREATE TABLE IF NOT EXISTS cache (
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    hit_count   INTEGER DEFAULT 0,
    PRIMARY KEY (key, session_id)
);
"""

_MIGRATION_SQL = """
ALTER TABLE sessions ADD COLUMN embedding BLOB;
ALTER TABLE facts ADD COLUMN embedding BLOB;
CREATE TABLE IF NOT EXISTS doc_index (doc_token TEXT PRIMARY KEY, doc_type TEXT NOT NULL, title TEXT, content TEXT NOT NULL, summary TEXT, embedding BLOB, source_session TEXT, indexed_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS doc_index_fts USING fts5(title, content, summary, content=doc_index, content_rowid=rowid);
CREATE TRIGGER IF NOT EXISTS doc_index_ai AFTER INSERT ON doc_index BEGIN INSERT INTO doc_index_fts(rowid, title, content, summary) VALUES (new.rowid, new.title, new.content, new.summary); END;
CREATE TRIGGER IF NOT EXISTS doc_index_au AFTER UPDATE ON doc_index BEGIN DELETE FROM doc_index_fts WHERE rowid=old.rowid; INSERT INTO doc_index_fts(rowid, title, content, summary) VALUES (new.rowid, new.title, new.content, new.summary); END;
"""


def _get_db() -> sqlite3.Connection:
    global _db
    if _db is not None:
        return _db
    _db = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    _db.execute("PRAGMA journal_mode=WAL")
    _db.execute("PRAGMA foreign_keys=ON")
    try:
        _db.execute("PRAGMA integrity_check")
        _db.executescript(_SCHEMA_SQL)
        _apply_migrations(_db)
    except sqlite3.DatabaseError:
        _db.close()
        _db = None
        _rebuild_db()
        _db = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute("PRAGMA foreign_keys=ON")
        _db.executescript(_SCHEMA_SQL)
        _apply_migrations(_db)
    _db.commit()
    return _db


def _apply_migrations(db: sqlite3.Connection):
    """Apply schema migrations idempotently."""
    for stmt in _MIGRATION_SQL.strip().split("\n"):
        stmt = stmt.strip().rstrip(";")
        if not stmt:
            continue
        try:
            db.execute(stmt)
        except sqlite3.OperationalError:
            pass  # column/table already exists
    db.commit()


def _rebuild_db():
    db_path = Path(config.DB_PATH)
    if db_path.exists():
        backup = db_path.with_suffix(f".corrupt.{int(time.time())}.db")
        shutil.move(str(db_path), str(backup))
        logger.log_error(
            "memory",
            "db_rebuild",
            "DatabaseCorrupt",
            stderr=f"Backed up corrupt DB to {backup.name}",
        )
    for suffix in ("-wal", "-shm"):
        wal = db_path.with_name(db_path.name + suffix)
        if wal.exists():
            wal.unlink()


def _reset_and_reconnect():
    global _db
    with _db_lock:
        if _db is not None:
            try:
                _db.close()
            except Exception:
                pass
            _db = None
        _rebuild_db()
        return _get_db()
