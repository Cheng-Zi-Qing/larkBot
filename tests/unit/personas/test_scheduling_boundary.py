from __future__ import annotations

import re
from collections.abc import Callable

import pytest

import personas

build_system_prompt: Callable[[str], str] = personas.build_system_prompt


@pytest.mark.parametrize("persona_key", ["assistant", "analyst", "pm", "reviewer"])
def test_every_persona_knows_scheduling_lives_in_jobs_yaml(persona_key: str) -> None:
    prompt = build_system_prompt(persona_key)

    assert "data/jobs.yaml" in prompt
    assert re.search(r"(?<![\w/])/jobs\b", prompt) is None
    assert "list_jobs" in prompt
    assert "propose_job_change" in prompt
    assert "不能自己安排定时执行" in prompt
    assert "不要说“已记下”" in prompt
