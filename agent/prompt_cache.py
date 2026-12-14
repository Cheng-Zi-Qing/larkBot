from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import config
import llm

Message = dict[str, Any]


def with_cache_breakpoint(messages: Sequence[Message], *, model: str) -> list[Message]:
    marked = list(messages)
    if not marked or not _caches(model) or marked[-1].get("role") != "user":
        return marked
    marked[-1] = {**marked[-1], "content": _marked_content(marked[-1].get("content"))}
    return marked


def _caches(model: str) -> bool:
    return (
        config.LLM_PROVIDER == "anthropic"
        and config.LLM_PROMPT_CACHE
        and model.startswith(llm.CACHEABLE_MODEL_PREFIX)
    )


def _marked_content(content: object) -> object:
    if isinstance(content, str):
        return [{"type": "text", "text": content, "cache_control": llm.CACHE_CONTROL}]
    if isinstance(content, list) and content and isinstance(content[-1], dict):
        return [*content[:-1], {**content[-1], "cache_control": llm.CACHE_CONTROL}]
    return content
