from __future__ import annotations

# Import order sets the LLM tool order; pinned by test_registration_order.py.
# isort: off
from . import assistant, pm, analyst, ops  # noqa: F401
# isort: on

PERSONA_CATEGORIES: dict[str, set[str] | None] = {
    "assistant": None,  # all categories
    "pm": {"read", "write", "organize", "research"},
    "analyst": {"read", "write", "research"},
    "ops": {"read", "write", "organize", "communicate", "research"},
    "reviewer": {"read", "write", "research"},
}
