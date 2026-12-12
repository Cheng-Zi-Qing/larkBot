from __future__ import annotations

import json
import sqlite3
import threading
import time

import config
import embedding
from memory import session
from memory.store import _db_lock, _get_db
from memory.summary import _get_summary_client

_DOC_TOOLS = {
    "read_doc": "doc",
    "create_doc": "doc",
    "edit_doc": "doc",
    "read_sheet": "sheet",
    "create_sheet": "sheet",
    "read_table": "bitable",
}

_DOC_SUMMARY_PROMPT = "请用100字以内中文概括以下文档的核心内容:\n{content}"


def _extract_doc_token(tool_name: str, tool_input: dict, tool_output: str) -> str | None:
    """Extract a stable document identifier from tool input/output."""
    # From input
    for key in ("doc", "sheet", "base_token"):
        val = tool_input.get(key, "")
        if val:
            # Strip URL to token if needed
            if "/" in val:
                val = val.rstrip("/").split("/")[-1]
                # Remove query params
                if "?" in val:
                    val = val.split("?")[0]
            return val

    # From output (created docs return doc_id)
    try:
        data = json.loads(tool_output)
        if isinstance(data, dict):
            inner = data.get("data", data)
            for key in ("document_id", "doc_token", "spreadsheet_token"):
                if inner.get(key):
                    return inner[key]
            doc = inner.get("document", {})
            if isinstance(doc, dict):
                for key in ("document_id", "doc_token"):
                    if doc.get(key):
                        return doc[key]
    except (json.JSONDecodeError, TypeError):
        pass
    return None


def _extract_title(tool_input: dict, tool_output: str) -> str:
    """Extract document title from tool input or output."""
    title = tool_input.get("title", "")
    if title:
        return title
    try:
        data = json.loads(tool_output)
        if isinstance(data, dict):
            inner = data.get("data", data)
            for key in ("title", "name"):
                if inner.get(key):
                    return inner[key]
    except (json.JSONDecodeError, TypeError):
        pass
    return ""


def try_index_document(tool_name: str, tool_input: dict, tool_output: str):
    """Attempt to index a document after a successful doc tool call. Non-blocking."""
    doc_type = _DOC_TOOLS.get(tool_name)
    if not doc_type:
        return

    doc_token = _extract_doc_token(tool_name, tool_input, tool_output)
    if not doc_token:
        return

    # Only index if content is substantial (>200 chars)
    content = tool_output[:5000] if len(tool_output) > 5000 else tool_output
    if len(content) < 200:
        return

    title = _extract_title(tool_input, tool_output)
    session_id = session._current_session_id or ""

    threading.Thread(
        target=_index_document_async,
        args=(doc_token, doc_type, title, content, session_id),
        daemon=True,
    ).start()


def _index_document_async(
    doc_token: str,
    doc_type: str,
    title: str,
    content: str,
    session_id: str,
):
    """Index document content into doc_index table with optional embedding."""
    now = int(time.time())

    # Generate summary via LLM (if content is long enough)
    summary = ""
    if len(content) > 500:
        try:
            client = _get_summary_client()
            resp = client.chat(
                messages=[
                    {"role": "user", "content": _DOC_SUMMARY_PROMPT.format(content=content[:3000])}
                ],
                system="你是一个文档摘要助手。只输出摘要文本，不要输出其他内容。",
                tools=[],
                model=config.LLM_SUMMARY_MODEL,
                max_tokens=256,
            )
            summary = (resp.text or "").strip()[:200]
        except Exception:
            summary = content[:200]
    else:
        summary = content[:200]

    # Generate embedding
    emb = None
    if embedding.enabled():
        embed_text = f"{title} {summary}" if title else summary
        emb = embedding.get_embedding(embed_text)

    try:
        with _db_lock:
            db = _get_db()
            existing = db.execute(
                "SELECT rowid FROM doc_index WHERE doc_token = ?", (doc_token,)
            ).fetchone()
            if existing:
                db.execute(
                    "UPDATE doc_index SET title=?, content=?, summary=?, embedding=?, "
                    "source_session=?, updated_at=? WHERE doc_token=?",
                    (title, content, summary, emb, session_id, now, doc_token),
                )
            else:
                db.execute(
                    "INSERT INTO doc_index (doc_token, doc_type, title, content, summary, "
                    "embedding, source_session, indexed_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (doc_token, doc_type, title, content, summary, emb, session_id, now, now),
                )
            db.commit()
    except sqlite3.DatabaseError:
        pass
