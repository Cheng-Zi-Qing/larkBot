from __future__ import annotations

import sys

# Import order sets the LLM tool order; pinned by test_registration_order.py.
# isort: off
from bot.formatter import TOOL_LABELS  # noqa: F401
from bot.router import handle_message  # noqa: F401
import web_tools  # noqa: F401
import memory  # noqa: F401
import persona_tools  # noqa: F401
import plan_tool  # noqa: F401
# isort: on


def main():
    """Bot 入口：启动 event consumer + 主循环。"""
    import json
    import os

    import config
    import hooks
    import logger
    from bot.consumer import shutdown_consumer, start_event_consumer
    from bot.jobs_runtime import install_sigterm_handler, start_jobs_runtime
    from bot.lifecycle import run_all
    from bot.router import _executor, shutdown
    from bot.router import handle_message as _handle
    from extensions import load_custom_tools

    config.validate()
    hooks.load_custom_hooks()
    load_custom_tools(config.TOOLS_CUSTOM_DIR)
    install_sigterm_handler()
    jobs_runtime = None
    proc = None

    try:
        jobs_runtime = start_jobs_runtime(os.environ)
        proc = start_event_consumer()
        print("[BOT] Listening for messages...", file=sys.stderr)
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
                _executor.submit(_handle, event)
            except json.JSONDecodeError:
                logger.log_error("system", "bot", "json_parse", stderr=f"Bad line: {line[:200]}")
    except KeyboardInterrupt:
        print("\n[BOT] Shutting down...", file=sys.stderr)
    finally:
        run_all(
            [
                *([jobs_runtime.shutdown] if jobs_runtime is not None else []),
                shutdown,
                *([lambda: shutdown_consumer(proc)] if proc is not None else []),
            ]
        )


if __name__ == "__main__":
    main()
