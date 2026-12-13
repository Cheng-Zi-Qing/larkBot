from __future__ import annotations

import sqlite3
import time
from datetime import datetime

import embedding
from memory.session import _serialize_content, load_session_messages
from memory.store import _TZ, _db_lock, _get_db, _reset_and_reconnect
from tools import ToolDef, _schema, register


def search_doc_index(query_text: str, top_k: int = 3) -> list[dict]:
    """Search doc_index via FTS5 + embedding hybrid. Returns list of dicts."""
    results: list[dict] = []
    fts_ids: list[str] = []
    sem_ids: list[str] = []
    doc_map: dict[str, dict] = {}

    try:
        with _db_lock:
            db = _get_db()
            # FTS5 keyword search
            fts_query = _escape_fts(query_text)
            fts_rows = db.execute(
                "SELECT d.doc_token, d.doc_type, d.title, d.summary, d.updated_at "
                "FROM doc_index_fts f JOIN doc_index d ON f.rowid = d.rowid "
                "WHERE doc_index_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_query, top_k),
            ).fetchall()
            for doc_token, doc_type, title, summary, updated_at in fts_rows:
                fts_ids.append(doc_token)
                doc_map[doc_token] = {
                    "doc_token": doc_token,
                    "doc_type": doc_type,
                    "title": title or "",
                    "summary": summary or "",
                    "updated_at": updated_at,
                }
    except sqlite3.DatabaseError:
        pass

    # Embedding semantic search
    if embedding.enabled() and query_text:
        query_vec = embedding.get_embedding(query_text)
        if query_vec:
            try:
                with _db_lock:
                    db = _get_db()
                    emb_rows = db.execute(
                        "SELECT doc_token, embedding FROM doc_index WHERE embedding IS NOT NULL"
                    ).fetchall()
                candidates = [(dt, emb) for dt, emb in emb_rows]
                ranked = embedding.search_by_embedding(query_vec, candidates, top_k=top_k)
                sem_ids = [dt for dt, score in ranked if score > 0.3]

                # Fetch data for semantic-only hits
                for dt in sem_ids:
                    if dt not in doc_map:
                        with _db_lock:
                            db = _get_db()
                            row = db.execute(
                                "SELECT doc_token, doc_type, title, summary, updated_at "
                                "FROM doc_index WHERE doc_token = ?",
                                (dt,),
                            ).fetchone()
                        if row:
                            doc_map[dt] = {
                                "doc_token": row[0],
                                "doc_type": row[1],
                                "title": row[2] or "",
                                "summary": row[3] or "",
                                "updated_at": row[4],
                            }
            except sqlite3.DatabaseError:
                pass

    # RRF merge
    merged = _rrf_merge(fts_ids, sem_ids, k=60)
    for dt in merged[:top_k]:
        if dt in doc_map:
            results.append(doc_map[dt])

    return results


_TIME_RANGE_MAP = {
    "1d": 86400,
    "3d": 259200,
    "7d": 604800,
    "30d": 2592000,
}


def _escape_fts(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def recall_memory(inputs: dict) -> str:
    try:
        session_id = inputs.get("session_id")
        if session_id:
            return _recall_expand(session_id)
        return _recall_search(inputs)
    except sqlite3.DatabaseError:
        _reset_and_reconnect()
        return "记忆数据库已重建，历史记忆已丢失。请重试。"


def _recall_expand(session_id: str) -> str:
    with _db_lock:
        db = _get_db()
        row = db.execute(
            "SELECT summary, base_tags, people, topic, action, entity, extra_tags, start_time, end_time "
            "FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()

    if not row:
        return f"未找到 session: {session_id}"

    summary, base_tags, people, topic, action, entity, extra, start, end = row
    messages = load_session_messages(session_id)

    header = f"Session: {session_id}\n"
    header += f"时间: {_fmt_time(start)} ~ {_fmt_time(end)}\n"
    if summary:
        header += f"摘要: {summary}\n"
    tags_parts = []
    if base_tags:
        tags_parts.append(base_tags)
    if people:
        tags_parts.append(f"人物: {people}")
    if topic:
        tags_parts.append(f"主题: {topic}")
    if header:
        header += f"标签: {' | '.join(tags_parts)}\n"
    header += "\n--- 对话记录 ---\n"

    parts = [header]
    total_len = len(header)
    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")
        if role == "user" and isinstance(content, str):
            line = f"用户: {content}\n"
        elif role == "assistant":
            if isinstance(content, str):
                line = f"助手: {content}\n"
            else:
                line = f"助手: {_serialize_content(content)[:300]}\n"
        else:
            continue
        total_len += len(line)
        if total_len > 4000:
            parts.append("... (对话过长，已截断)")
            break
        parts.append(line)

    return "".join(parts)


def _recall_search(inputs: dict) -> str:
    now = int(time.time())

    time_range = inputs.get("time_range", "all")
    min_time = 0
    if time_range in _TIME_RANGE_MAP:
        min_time = now - _TIME_RANGE_MAP[time_range]

    # Build FTS5 query
    fts_terms = []
    for field in ("topic", "people", "action", "entity"):
        val = inputs.get(field)
        if val:
            fts_terms.append(f"{field}: {_escape_fts(val)}")
    keyword = inputs.get("keyword")
    if keyword:
        fts_terms.append(_escape_fts(keyword))

    # Build query text for embedding search
    query_text = " ".join(
        v for v in [keyword, inputs.get("topic"), inputs.get("people"), inputs.get("entity")] if v
    )

    results_parts = []

    # --- FTS5 session search ---
    with _db_lock:
        db = _get_db()

        if fts_terms:
            fts_query = " OR ".join(fts_terms)
            rows = db.execute(
                "SELECT s.session_id, s.start_time, s.end_time, s.summary, "
                "s.base_tags, s.people, s.topic, s.action, s.entity, s.extra_tags, rank "
                "FROM sessions_fts f JOIN sessions s ON f.rowid = s.rowid "
                "WHERE sessions_fts MATCH ? AND s.start_time >= ? AND s.end_time IS NOT NULL "
                "ORDER BY rank LIMIT 5",
                (fts_query, min_time),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT session_id, start_time, end_time, summary, "
                "base_tags, people, topic, action, entity, extra_tags, 0 "
                "FROM sessions WHERE end_time IS NOT NULL AND start_time >= ? "
                "ORDER BY start_time DESC LIMIT 5",
                (min_time,),
            ).fetchall()

    fts_session_ids = [r[0] for r in rows]
    fts_session_map = {r[0]: r for r in rows}

    # --- Embedding semantic search (if enabled) ---
    sem_session_ids: list[str] = []
    if embedding.enabled() and query_text:
        query_vec = embedding.get_embedding(query_text)
        if query_vec:
            with _db_lock:
                db = _get_db()
                emb_rows = db.execute(
                    "SELECT session_id, embedding FROM sessions "
                    "WHERE embedding IS NOT NULL AND end_time IS NOT NULL AND start_time >= ?",
                    (min_time,),
                ).fetchall()
            candidates = [(sid, emb) for sid, emb in emb_rows]
            ranked = embedding.search_by_embedding(query_vec, candidates, top_k=5)
            sem_session_ids = [sid for sid, score in ranked if score > 0.3]

    # --- Merge via RRF (Reciprocal Rank Fusion) ---
    merged_ids = _rrf_merge(fts_session_ids, sem_session_ids, k=60)

    # Fetch full data for any semantic-only hits
    for sid in merged_ids:
        if sid not in fts_session_map:
            with _db_lock:
                db = _get_db()
                row = db.execute(
                    "SELECT session_id, start_time, end_time, summary, "
                    "base_tags, people, topic, action, entity, extra_tags, 0 "
                    "FROM sessions WHERE session_id = ?",
                    (sid,),
                ).fetchone()
            if row:
                fts_session_map[sid] = row

    if merged_ids:
        results_parts.append(f"## 相关历史 Session (共 {len(merged_ids)} 条)\n")
        for i, sid in enumerate(merged_ids[:5], 1):
            row = fts_session_map.get(sid)
            if not row:
                continue
            _, start, end, summary, base_tags, people, topic, action, entity, extra, _ = row
            results_parts.append(
                f"{i}. [{sid}] {_fmt_time(start)} ~ {_fmt_time(end)}\n"
                f"   摘要: {summary or '(无)'}\n"
            )
            tag_parts = []
            if base_tags:
                tag_parts.append(base_tags)
            if people:
                tag_parts.append(f"人物: {people}")
            if topic:
                tag_parts.append(f"主题: {topic}")
            if tag_parts:
                results_parts.append(f"   标签: {' | '.join(tag_parts)}\n")
            results_parts.append(f'   → 调用 recall_memory(session_id="{sid}") 查看完整对话\n\n')

    # Search facts
    if keyword or any(inputs.get(f) for f in ("topic", "people", "entity")):
        fact_terms = []
        for val in [keyword, inputs.get("topic"), inputs.get("people"), inputs.get("entity")]:
            if val:
                fact_terms.append(_escape_fts(val))
        fact_query = " OR ".join(fact_terms)
        with _db_lock:
            db = _get_db()
            fact_rows = db.execute(
                "SELECT f2.fact_text, f2.source_session, f2.created_at "
                "FROM facts_fts f JOIN facts f2 ON f.rowid = f2.id "
                "WHERE facts_fts MATCH ? ORDER BY rank LIMIT 5",
                (fact_query,),
            ).fetchall()

        if fact_rows:
            results_parts.append(f"## 相关事实 (共 {len(fact_rows)} 条)\n")
            for fact_text, src, created in fact_rows:
                results_parts.append(f"- {fact_text} (来源: {src}, {_fmt_time(created)})\n")

    # --- Document index search ---
    if query_text:
        doc_results = search_doc_index(query_text, top_k=3)
        if doc_results:
            results_parts.append(f"\n## 相关文档 (共 {len(doc_results)} 条)\n")
            for i, doc in enumerate(doc_results, 1):
                title = doc.get("title") or "(无标题)"
                summary = doc.get("summary") or "(无摘要)"
                doc_type = doc.get("doc_type", "doc")
                updated = _fmt_time(doc.get("updated_at"))
                results_parts.append(
                    f"{i}. [{doc_type}] {title}\n"
                    f"   摘要: {summary}\n"
                    f"   更新: {updated} | token: {doc.get('doc_token', '')}\n\n"
                )

    if not results_parts:
        return "未找到相关历史记忆。"

    return "".join(results_parts)


def _rrf_merge(list_a: list[str], list_b: list[str], k: int = 60) -> list[str]:
    """Reciprocal Rank Fusion merge of two ranked lists."""
    scores: dict[str, float] = {}
    for rank, item in enumerate(list_a):
        scores[item] = scores.get(item, 0) + 1.0 / (k + rank + 1)
    for rank, item in enumerate(list_b):
        scores[item] = scores.get(item, 0) + 1.0 / (k + rank + 1)
    return sorted(scores, key=scores.get, reverse=True)


def _fmt_time(ts: int | None) -> str:
    if not ts:
        return "?"
    return datetime.fromtimestamp(ts, _TZ).strftime("%Y-%m-%d %H:%M")


register(
    ToolDef(
        name="recall_memory",
        area="core",
        description="搜索历史对话记忆",
        identity="",
        category="research",
        label="回忆记忆",
        claude_schema=_schema(
            "recall_memory",
            "搜索历史对话记忆。当用户提到过去的对话、之前做过的事、或需要历史上下文时调用。"
            "可以按主题、人名、动作、实体、关键词和时间范围搜索。"
            "也可以传 session_id 展开某个 session 的完整对话记录。",
            {
                "session_id": {
                    "type": "string",
                    "description": "展开某个 session 的完整对话记录。传了则忽略其他参数。",
                },
                "topic": {"type": "string", "description": "主题关键词"},
                "people": {"type": "string", "description": "相关人名"},
                "action": {"type": "string", "description": "动作类型"},
                "entity": {"type": "string", "description": "实体名称"},
                "keyword": {"type": "string", "description": "全文搜索关键词"},
                "time_range": {
                    "type": "string",
                    "enum": ["1d", "3d", "7d", "30d", "all"],
                    "description": "时间范围，默认 all",
                },
            },
        ),
        python_func=recall_memory,
    )
)
