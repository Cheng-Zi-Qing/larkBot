from __future__ import annotations

# Import order sets the LLM tool order; pinned by test_registration_order.py.
# isort: off
from bot.formatter import TOOL_LABELS
from bot.router import handle_message
import web_tools  # noqa: F401
import memory  # noqa: F401
import persona_tools  # noqa: F401
import plan_tool  # noqa: F401
import job_tools  # noqa: F401
import local_tools  # noqa: F401
from bot.app import main
# isort: on

__all__ = ["TOOL_LABELS", "handle_message", "main"]
