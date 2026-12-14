from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

Message = dict[str, Any]
TOOL_USE = "tool_use"
CHARS_PER_TOKEN = 2
SUMMARY_HEADING = "[前面对话的摘要]"
SUMMARY_ACK = "好，我记着这些，接着往下说。"


def compacted(
    messages: Sequence[Message],
    *,
    compact_at_tokens: int,
    keep_tokens: int,
    summarize: Callable[[list[Message]], str | None],
) -> list[Message]:
    answered = _answered(messages)
    sizes = [_message_tokens(message) for message in answered]
    if sum(sizes) <= compact_at_tokens:
        return resumable(answered, max_messages=len(answered))
    cut = _recent_question(answered, _tail_start(sizes, keep_tokens))
    if cut is None:
        return resumable(answered, max_messages=len(answered))
    summary = summarize(answered[:cut]) if cut else None
    recent = answered[cut:]
    if not summary:
        return recent
    return [
        {"role": "user", "content": f"{SUMMARY_HEADING}\n{summary}"},
        {"role": "assistant", "content": SUMMARY_ACK},
        *recent,
    ]


def estimated_tokens(messages: Sequence[Message]) -> int:
    return sum(_message_tokens(message) for message in messages)


def _message_tokens(message: Message) -> int:
    size = len(json.dumps(message, ensure_ascii=False, default=str))
    return -(-size // CHARS_PER_TOKEN)


def _tail_start(sizes: Sequence[int], keep_tokens: int) -> int:
    kept = 0
    for index in range(len(sizes) - 1, -1, -1):
        kept += sizes[index]
        if kept >= keep_tokens:
            return index
    return 0


def resumable(messages: Sequence[Message], *, max_messages: int) -> list[Message]:
    answered = _answered(messages)
    start = max(0, len(answered) - max_messages)
    for index in range(start, len(answered)):
        if _is_a_question(answered[index]):
            return answered[index:]
    return []


def _answered(messages: Sequence[Message]) -> list[Message]:
    answered = list(messages)
    while answered and _calls_a_tool(answered[-1]):
        answered.pop()
    return answered


def _recent_question(messages: list[Message], start: int) -> int | None:
    later = [i for i in range(max(0, start), len(messages)) if _is_a_question(messages[i])]
    if later:
        return later[0]
    earlier = [i for i in range(min(start, len(messages))) if _is_a_question(messages[i])]
    return earlier[-1] if earlier else None


def _calls_a_tool(message: Message) -> bool:
    content = message.get("content")
    return (
        message.get("role") == "assistant"
        and isinstance(content, list)
        and any(_block_type(block) == TOOL_USE for block in content)
    )


def _is_a_question(message: Message) -> bool:
    content = message.get("content")
    if message.get("role") != "user":
        return False
    return isinstance(content, str) or (
        isinstance(content, list) and all(_block_type(block) == "text" for block in content)
    )


def _block_type(block: object) -> object:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
