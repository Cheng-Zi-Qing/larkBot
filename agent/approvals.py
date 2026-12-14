from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from shared.lark_cli import ZERO_WIDTH_SPACE

SIGNATURE_HEX_CHARS = 16


def call_signature(tool_name: str, tool_input: Mapping[str, object]) -> str:
    canonical = json.dumps(_normalized(tool_input), sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:SIGNATURE_HEX_CHARS]
    return f"{tool_name}:{digest}"


def _normalized(value: object) -> object:
    if isinstance(value, str):
        return value.strip().removeprefix(ZERO_WIDTH_SPACE)
    if isinstance(value, Mapping):
        return {str(key): _normalized(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_normalized(item) for item in value]
    return value
