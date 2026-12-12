from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable

import config
import hooks
from bot import consumer, inbox, jobs_runtime, router
from bot.lifecycle import run_all
from extensions import load_custom_tools

LINE_EXCERPT_CHARS = 200
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    _validate_config()
    hooks.load_custom_hooks()
    load_custom_tools(config.TOOLS_CUSTOM_DIR)
    jobs_runtime.install_sigterm_handler()
    runtime = None
    process = None
    try:
        runtime = jobs_runtime.start_jobs_runtime(os.environ)
        process = consumer.start_event_consumer()
        logger.info("bot.listening")
        for line in process.stdout or ():
            _dispatch(line.strip())
    except KeyboardInterrupt:
        logger.info("bot.shutting_down")
    finally:
        run_all(
            [
                *([runtime.shutdown] if runtime is not None else []),
                router.shutdown,
                *([lambda: consumer.shutdown_consumer(process)] if process is not None else []),
            ]
        )


def _validate_config() -> None:
    validate: Callable[[], None] = config.validate
    validate()


def _dispatch(line: str) -> None:
    if not line:
        return
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        logger.warning("bot.event_parse_failed line=%s", line[:LINE_EXCERPT_CHARS])
        return
    router._executor.submit(inbox.handle_event, event)
