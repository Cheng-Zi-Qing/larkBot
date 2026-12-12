from __future__ import annotations

import json
import re
import sqlite3
import threading

import config
import embedding
import llm
import logger
from memory.store import _db_lock, _get_db

_SUMMARY_PROMPT = """请根据以下对话记录生成摘要、标签和事实。

## 对话记录
{history}

## 要求
输出严格的 JSON 格式（不要包含其他文字），结构如下：
{{
  "summary": "200字以内中文摘要，概括用户意图、关键操作和结果",
  "tags": {{
    "people": ["人名"],
    "topic": "主题关键词",
    "action": ["动作，优先用：查询/创建/修改/删除/分析/讨论/提醒/搜索"],
    "entity": ["实体名"],
    "extra": ["0-2个补充标签"]
  }},
  "facts": ["持久事实，如 '张三是产品经理'、'北极星项目预计6月上线'。没有则为空数组。"]
}}"""


def _compress_history(messages: list[dict]) -> str:
    parts = []
    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")

        if role == "user":
            if isinstance(content, str):
                parts.append(f"用户: {content}")
            # tool_result lists — skip (drop raw tool output)
            continue

        if role == "assistant":
            if isinstance(content, str):
                if content:
                    parts.append(f"助手: {content}")
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict):
                        if block.get("type") == "text" and block.get("text"):
                            parts.append(f"助手: {block['text']}")
                        elif block.get("type") == "tool_use":
                            name = block.get("name", "?")
                            inp = block.get("input", {})
                            brief = ", ".join(
                                f"{k}={str(v)[:50]}" for k, v in list(inp.items())[:3]
                            )
                            parts.append(f"[调用工具 {name}({brief})]")
                    elif hasattr(block, "type"):
                        if block.type == "text" and hasattr(block, "text"):
                            parts.append(f"助手: {block.text}")
                        elif block.type == "tool_use":
                            name = getattr(block, "name", "?")
                            inp = getattr(block, "input", {})
                            brief = ", ".join(
                                f"{k}={str(v)[:50]}" for k, v in list(inp.items())[:3]
                            )
                            parts.append(f"[调用工具 {name}({brief})]")

            # OpenAI format: tool_calls is a separate key
            tool_calls = msg.get("tool_calls")
            if tool_calls:
                for tc in tool_calls:
                    func = tc.get("function", {})
                    name = func.get("name", "?")
                    try:
                        args = json.loads(func.get("arguments", "{}"))
                    except json.JSONDecodeError:
                        args = {}
                    brief = ", ".join(f"{k}={str(v)[:50]}" for k, v in list(args.items())[:3])
                    parts.append(f"[调用工具 {name}({brief})]")
            continue

    return "\n".join(parts)


def _parse_llm_json(text: str) -> dict | None:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*\n?(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


_summary_client = None


def _get_summary_client():
    global _summary_client
    if _summary_client is not None:
        return _summary_client
    model = config.LLM_SUMMARY_MODEL
    is_anthropic_model = model.startswith("claude")
    if config.LLM_PROVIDER == "anthropic" and not is_anthropic_model:
        _summary_client = llm.OpenAIClient.__new__(llm.OpenAIClient)
        import httpx as _httpx
        from openai import OpenAI

        kwargs: dict = {
            "api_key": config.ANTHROPIC_API_KEY,
            "timeout": _httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0),
        }
        if config.ANTHROPIC_BASE_URL:
            base = config.ANTHROPIC_BASE_URL.rstrip("/")
            if not base.endswith("/v1"):
                base += "/v1"
            kwargs["base_url"] = base
        _summary_client._client = OpenAI(**kwargs)
    else:
        _summary_client = llm.get_client()
    return _summary_client


def _run_summarization(compressed: str, session_id: str, now: int, base_tags: set[str]):
    base_tags_json = json.dumps(sorted(base_tags), ensure_ascii=False)

    try:
        client = _get_summary_client()
        prompt = _SUMMARY_PROMPT.format(history=compressed)
        response = client.chat(
            messages=[{"role": "user", "content": prompt}],
            system="你是一个对话摘要助手。严格按 JSON 格式输出，不要输出其他文字。",
            tools=[],
            model=config.LLM_SUMMARY_MODEL,
            max_tokens=1024,
        )
        parsed = _parse_llm_json(response.text or "")
    except Exception as e:
        logger.log_error("memory", "summarization", type(e).__name__, stderr=str(e))
        try:
            with _db_lock:
                db = _get_db()
                db.execute(
                    "UPDATE sessions SET end_time = ?, summary = ?, base_tags = ? WHERE session_id = ?",
                    (now, "[摘要生成失败]", base_tags_json, session_id),
                )
                db.commit()
        except sqlite3.DatabaseError:
            pass
        return

    if not parsed:
        try:
            with _db_lock:
                db = _get_db()
                db.execute(
                    "UPDATE sessions SET end_time = ?, summary = ?, base_tags = ? WHERE session_id = ?",
                    (now, compressed[:200], base_tags_json, session_id),
                )
                db.commit()
        except sqlite3.DatabaseError:
            pass
        return

    summary = parsed.get("summary", "")[:500]
    tags = parsed.get("tags", {})
    people = (
        ", ".join(tags.get("people", []))
        if isinstance(tags.get("people"), list)
        else str(tags.get("people", ""))
    )
    topic = str(tags.get("topic", ""))
    action = (
        ", ".join(tags.get("action", []))
        if isinstance(tags.get("action"), list)
        else str(tags.get("action", ""))
    )
    entity = (
        ", ".join(tags.get("entity", []))
        if isinstance(tags.get("entity"), list)
        else str(tags.get("entity", ""))
    )
    extra = (
        ", ".join(tags.get("extra", []))
        if isinstance(tags.get("extra"), list)
        else str(tags.get("extra", ""))
    )

    try:
        with _db_lock:
            db = _get_db()
            db.execute(
                "UPDATE sessions SET end_time=?, summary=?, base_tags=?, people=?, topic=?, action=?, entity=?, extra_tags=? "
                "WHERE session_id=?",
                (now, summary, base_tags_json, people, topic, action, entity, extra, session_id),
            )

            facts = parsed.get("facts", [])
            for fact in facts:
                if isinstance(fact, str) and fact.strip():
                    db.execute(
                        "INSERT INTO facts (fact_text, source_session, created_at) VALUES (?, ?, ?)",
                        (fact.strip(), session_id, now),
                    )

            db.commit()
    except sqlite3.DatabaseError:
        pass

    # Generate embeddings asynchronously (non-blocking)
    if embedding.enabled():
        threading.Thread(
            target=_embed_session_and_facts,
            args=(session_id, summary, parsed.get("facts", [])),
            daemon=True,
        ).start()


def _embed_session_and_facts(session_id: str, summary: str, facts: list):
    """Generate and store embeddings for a session summary and its facts."""
    try:
        # Embed the session summary
        if summary:
            session_vec = embedding.get_embedding(summary)
            if session_vec:
                with _db_lock:
                    db = _get_db()
                    db.execute(
                        "UPDATE sessions SET embedding = ? WHERE session_id = ?",
                        (session_vec, session_id),
                    )
                    db.commit()

        # Embed facts
        fact_texts = [f for f in facts if isinstance(f, str) and f.strip()]
        if fact_texts:
            vecs = embedding.get_embeddings_batch(fact_texts)
            with _db_lock:
                db = _get_db()
                for fact_text, vec in zip(fact_texts, vecs):
                    if vec:
                        db.execute(
                            "UPDATE facts SET embedding = ? "
                            "WHERE fact_text = ? AND source_session = ?",
                            (vec, fact_text.strip(), session_id),
                        )
                db.commit()
    except Exception:
        pass  # Non-critical: embedding failure doesn't affect core functionality
