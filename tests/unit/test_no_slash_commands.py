from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import personas

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("jobs", "bot", "personas", "job_tools.py", "shared")
FALLBACK_HANDLERS = frozenset({"bot/jobs_commands.py", "bot/commands.py"})
JOB_COMMAND = re.compile(r"(?<![\w/])/(jobs|job|logs|run|pause|resume|digest)\b")


def source_files() -> list[Path]:
    files: list[Path] = []
    for name in SCANNED:
        path = ROOT / name
        files += sorted(path.rglob("*.py")) if path.is_dir() else [path]
    return [path for path in files if str(path.relative_to(ROOT)) not in FALLBACK_HANDLERS]


def string_constants(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


@pytest.mark.parametrize("path", source_files(), ids=lambda path: str(path.relative_to(ROOT)))
def test_no_bot_text_tells_the_owner_to_type_a_job_command(path: Path) -> None:
    offending = [text for text in string_constants(path) if JOB_COMMAND.search(text)]

    assert offending == []


@pytest.mark.parametrize("persona_key", ["assistant", "analyst", "pm", "reviewer"])
def test_no_prompt_mentions_a_job_command(persona_key: str) -> None:
    assert JOB_COMMAND.search(personas.build_system_prompt(persona_key)) is None
