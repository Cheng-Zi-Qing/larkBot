from __future__ import annotations

import json
import logging
import os
import subprocess
import uuid
from collections.abc import Callable

import config
import hooks
from bot import consumer, inbox, jobs_runtime, router, self_check, supervisor
from bot.lifecycle import run_all
from extensions import load_custom_tools
from jobs.model import AlertKind
from shared import log_context

LINE_EXCERPT_CHARS = 200
RESTART_ALERT = (
    "⚠️ 飞书消息通道 10 分钟内断开了 {count} 次，每次都已自动重连。"
    "如果一直这样，检查那台 Mac 的网络和 lark-cli 登录状态。"
)

logger = logging.getLogger(__name__)


def main() -> None:
    log_context.configure()
    _validate_config()
    hooks.load_custom_hooks()
    load_custom_tools(config.TOOLS_CUSTOM_DIR)
    jobs_runtime.install_sigterm_handler()
    runtime = None
    supervising: supervisor.ConsumerSupervisor[subprocess.Popen[str]] | None = None
    try:
        runtime = jobs_runtime.start_jobs_runtime(os.environ)
        supervising = _consumer_supervisor(runtime)
        self_check.start_in_background(alert=_self_check_alert(runtime))
        logger.info("bot.listening")
        supervising.run()
    except KeyboardInterrupt:
        logger.info("bot.shutting_down")
    finally:
        running_consumer = supervising.current if supervising is not None else None
        run_all(
            [
                *([runtime.shutdown] if runtime is not None else []),
                router.shutdown,
                *(
                    [lambda: consumer.shutdown_consumer(running_consumer)]
                    if running_consumer is not None
                    else []
                ),
            ]
        )


def _consumer_supervisor(
    runtime: jobs_runtime.JobsRuntime,
) -> supervisor.ConsumerSupervisor[subprocess.Popen[str]]:
    def alert(recent_exits: int) -> None:
        runtime.alert_owner(
            AlertKind.CONSUMER_RESTARTS,
            RESTART_ALERT.format(count=recent_exits),
            idempotency_key=f"consumer-restarts-{uuid.uuid4().hex}",
        )

    return supervisor.ConsumerSupervisor(
        start=consumer.start_event_consumer,
        stop=consumer.shutdown_consumer,
        consume=_consume,
        alert=alert,
    )


def _self_check_alert(runtime: jobs_runtime.JobsRuntime) -> Callable[[str], None]:
    def alert(text: str) -> None:
        runtime.alert_owner(
            AlertKind.SELF_CHECK_FAILED, text, idempotency_key=f"self-check-{uuid.uuid4().hex}"
        )

    return alert


def _consume(process: subprocess.Popen[str]) -> None:
    for line in process.stdout or ():
        _dispatch(line.strip())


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
