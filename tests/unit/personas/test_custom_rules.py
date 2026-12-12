from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

import config
import personas
from personas.base import BASE_RULES

build_system_prompt: Callable[[str], str] = personas.build_system_prompt


def test_custom_rules_follow_the_base_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rules_file = tmp_path / "rules.md"
    rules_file.write_text("本机规则：回复不超过三句。", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONA_RULES_FILE", rules_file)

    prompt = build_system_prompt("assistant")

    assert BASE_RULES in prompt
    assert prompt.index("本机规则：回复不超过三句。") > prompt.index(BASE_RULES)


def test_prompt_is_unchanged_without_a_rules_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config, "PERSONA_RULES_FILE", tmp_path / "absent.md")

    prompt = build_system_prompt("assistant")

    assert prompt.endswith(BASE_RULES)
