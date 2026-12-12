from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)


def run_all(steps: Sequence[Callable[[], object]]) -> None:
    first_failure: Exception | None = None
    for step in steps:
        try:
            step()
        except Exception as failure:
            logger.exception("bot.shutdown_step_failed")
            first_failure = first_failure or failure
    if first_failure is not None:
        raise first_failure
