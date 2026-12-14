from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

MUTANTS_DIR = Path("mutants")
MODULES = (
    "jobs/policy.py",
    "jobs/schedule.py",
    "jobs/spec.py",
    "jobs/service.py",
    "jobs/cards.py",
    "jobs/interactive_cards.py",
    "shared/confirmation.py",
    "plans/journal.py",
    "shared/restart_policy.py",
    "docs_access/requests.py",
    "docs_access/undo.py",
    "docs_access/collab.py",
    "docs_access/sheets.py",
    "local_files/policy.py",
    "local_files/redact.py",
    "jobs/script_spec.py",
    "jobs/diagnosis.py",
    "agent/tool_limits.py",
    "agent/conversation.py",
    "agent/prompt_cache.py",
    "agent/compaction.py",
)
MIN_SCORE_PERCENT = 80
SURVIVED_EXIT_CODE = 0


def module_score(meta_path: Path) -> tuple[int, int]:
    exit_codes: dict[str, int | None] = json.loads(meta_path.read_text(encoding="utf-8"))[
        "exit_code_by_key"
    ]
    killed = sum(1 for code in exit_codes.values() if code not in (None, SURVIVED_EXIT_CODE))
    return killed, len(exit_codes)


def changed_modules(changed_paths: Sequence[str]) -> list[str]:
    changed = set(changed_paths)
    return [module for module in MODULES if module in changed]


def mutant_pattern(module: str) -> str:
    return module.removesuffix(".py").replace("/", ".") + ".*"


def gate(modules: Sequence[str]) -> int:
    failing: list[str] = []
    for module in modules:
        killed, total = module_score(MUTANTS_DIR / f"{module}.meta")
        percent = 100 * killed / total
        sys.stdout.write(f"{module}: {killed}/{total} killed ({percent:.1f}%)\n")
        if percent < MIN_SCORE_PERCENT:
            failing.append(module)
    if failing:
        sys.stderr.write(f"mutation score below {MIN_SCORE_PERCENT}%: {', '.join(failing)}\n")
        return 1
    return 0


def main(arguments: Sequence[str]) -> int:
    match list(arguments):
        case ["--pick"]:
            lines = changed_modules(sys.stdin.read().split())
        case ["--patterns", *modules]:
            lines = [mutant_pattern(module) for module in modules]
        case []:
            return gate(MODULES)
        case modules:
            return gate(modules)
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
