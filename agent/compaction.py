from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

import config
import llm

Message = dict[str, Any]
TRANSCRIPT_CHARS = 60_000
TOOL_INPUT_CHARS = 200
TOOL_RESULT_CHARS = 400
SUMMARY_TOKENS = 1500
SUMMARY_SYSTEM = (
    "你在帮一个飞书助手压缩它和用户之间较早的对话，压缩结果会替换原文，助手之后只看得到摘要。"
    "保留：用户的目标和偏好、做过的事和结果、提到的文档链接、ID、文件路径和人名、"
    "还没做完或答应过的事。不要编造，不要评价。用中文，不超过 800 字，只输出摘要。"
)
ROLE_NAMES = {"user": "用户", "assistant": "助手"}

logger = logging.getLogger(__name__)


def summarize(messages: Sequence[Message]) -> str | None:
    try:
        response = llm.get_client().chat(
            messages=[{"role": "user", "content": transcript(messages)}],
            system=SUMMARY_SYSTEM,
            tools=[],
            model=config.LLM_FAST_MODEL,
            max_tokens=SUMMARY_TOKENS,
        )
    except Exception:
        logger.exception("agent.compaction_failed messages=%s", len(messages))
        return None
    summary = (response.text or "").strip()
    logger.info("agent.compacted messages=%s summary_chars=%s", len(messages), len(summary))
    return summary or None


def transcript(messages: Sequence[Message]) -> str:
    lines = [f"{ROLE_NAMES.get(str(m.get('role')), m.get('role'))}：{_text(m)}" for m in messages]
    return "\n".join(lines)[-TRANSCRIPT_CHARS:]


def _text(message: Message) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part for part in map(_block_text, content) if part)
    return ""


def _block_text(block: object) -> str:
    kind = _field(block, "type")
    if kind == "text":
        return str(_field(block, "text") or "")
    if kind == "tool_use":
        arguments = json.dumps(_field(block, "input") or {}, ensure_ascii=False, default=str)
        return f"[调用 {_field(block, 'name')} {arguments[:TOOL_INPUT_CHARS]}]"
    if kind == "tool_result":
        return f"[结果 {str(_field(block, 'content') or '')[:TOOL_RESULT_CHARS]}]"
    return ""


def _field(block: object, name: str) -> object:
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)
