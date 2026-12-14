from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

Message = dict[str, Any]
TOOL_USE = "tool_use"
SUMMARY_HEADING = "[前面对话的摘要]"
SUMMARY_ACK = "好，我记着这些，接着往下说。"


def compacted(
    messages: Sequence[Message],
    *,
    max_messages: int,
    keep: int,
    summarize: Callable[[list[Message]], str | None],
) -> list[Message]:
    answered = _answered(messages)
    if len(answered) <= max_messages:
        return resumable(answered, max_messages=max_messages)
    cut = _recent_question(answered, len(answered) - keep)
    if cut is None:
        return resumable(answered, max_messages=max_messages)
    summary = summarize(answered[:cut]) if cut else None
    recent = answered[cut:]
    if not summary:
        return recent
    return [
        {"role": "user", "content": f"{SUMMARY_HEADING}\n{summary}"},
        {"role": "assistant", "content": SUMMARY_ACK},
        *recent,
    ]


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
