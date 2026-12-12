from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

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
    try:
        spec = importlib.util.spec_from_file_location(module_name, source)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {source}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        logger.exception("bot.custom_tool_failed", extra={"module_file": source.name})
        return False
    return True


def load_persona_rules(rules_file: Path) -> str:
    if not rules_file.is_file():
        return ""
    try:
        return rules_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        logger.exception("bot.persona_rules_failed", extra={"rules_file": str(rules_file)})
        return ""
