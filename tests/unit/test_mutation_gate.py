from __future__ import annotations

import io

import pytest

from scripts.mutation_gate import MODULES, changed_modules, main, mutant_pattern


def test_only_gated_modules_that_changed_are_mutated() -> None:
    changed = ["agent/loop.py", "jobs/service.py", "docs/CONVENTIONS.md", "agent/compaction.py"]

    assert changed_modules(changed) == [
        module for module in MODULES if module in {"jobs/service.py", "agent/compaction.py"}
    ]
    assert changed_modules(["README.md"]) == []


def test_a_module_maps_to_the_names_of_its_mutants() -> None:
    assert mutant_pattern("agent/compaction.py") == "agent.compaction.*"
    assert mutant_pattern("docs_access/requests.py") == "docs_access.requests.*"


def test_the_cli_picks_changed_modules_and_their_patterns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("agent/loop.py\nagent/compaction.py\n"))

    assert main(["--pick"]) == 0
    assert main(["--patterns", "agent/compaction.py", "jobs/spec.py"]) == 0

    assert capsys.readouterr().out == ("agent/compaction.py\nagent.compaction.*\njobs.spec.*\n")
