from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tools

logger = logging.getLogger(__name__)

CUSTOM_MODULE_PREFIX = "tools_custom"


@dataclass(frozen=True)
class LoadReport:
    loaded: tuple[str, ...]
    failed: tuple[str, ...]


def load_custom_tools(directory: Path) -> LoadReport:
    if not directory.is_dir():
        return LoadReport(loaded=(), failed=())
    loaded: list[str] = []
    failed: list[str] = []
    for source in sorted(directory.glob("*.py")):
        if source.name.startswith("_"):
            continue
        target = loaded if _load_module(source) else failed
        target.append(source.name)
    return LoadReport(loaded=tuple(loaded), failed=tuple(failed))


def _load_module(source: Path) -> bool:
    module_name = f"{CUSTOM_MODULE_PREFIX}.{source.stem}"
    before = dict(tools.TOOL_REGISTRY)
    try:
        spec = importlib.util.spec_from_file_location(module_name, source)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {source}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    except (Exception, SystemExit):
        sys.modules.pop(module_name, None)
        _restore_registry(before)
        logger.exception("bot.custom_tool_failed", extra={"module_file": source.name})
        return False
    if _is_acceptable(source, before):
        return True
    sys.modules.pop(module_name, None)
    _restore_registry(before)
    return False


def _restore_registry(snapshot: dict[str, Any]) -> None:
    tools.TOOL_REGISTRY.clear()
    tools.TOOL_REGISTRY.update(snapshot)


def _is_acceptable(source: Path, before: dict[str, Any]) -> bool:
    replaced = [name for name in before if tools.TOOL_REGISTRY.get(name) is not before[name]]
    if replaced:
        logger.error(
            "bot.custom_tool_conflict",
            extra={"module_file": source.name, "tool_names": replaced},
        )
        return False
    invalid = [
        name
        for name, tool in tools.TOOL_REGISTRY.items()
        if name not in before
        and (not _has_valid_schema(tool.claude_schema) or tool.area not in tools.TOOL_AREAS)
    ]
    if invalid:
        logger.error(
            "bot.custom_tool_invalid",
            extra={"module_file": source.name, "tool_names": invalid},
        )
        return False
    return True


def _has_valid_schema(schema: object) -> bool:
    if not isinstance(schema, dict):
        return False
    input_schema = schema.get("input_schema")
    return (
        _is_text(schema.get("name"))
        and _is_text(schema.get("description"))
        and isinstance(input_schema, dict)
        and input_schema.get("type") == "object"
    )


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_persona_rules(rules_file: Path) -> str:
    if not rules_file.is_file():
        return ""
    try:
        return rules_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        logger.exception("bot.persona_rules_failed", extra={"rules_file": str(rules_file)})
        return ""
