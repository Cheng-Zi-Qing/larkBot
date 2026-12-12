"""bot/consumer.py — lark-cli event consumer 进程管理。"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

READY_POLLS = 300
READY_POLL_SECONDS = 0.1


def start_event_consumer() -> subprocess.Popen:
    """启动 lark-cli event consume。"""
    proc = subprocess.Popen(
        [
            "lark-cli",
            "event",
            "consume",
            "im.message.receive_v1",
            "--as",
            "bot",
            "--jq",
            'select(.chat_type=="p2p" and .message_type=="text")',
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.PIPE,
        text=True,
        bufsize=1,
        preexec_fn=os.setsid,
    )

    ready = False

    def read_stderr():
        nonlocal ready
        for line in proc.stderr:
            line = line.rstrip()
            if "[event] ready" in line:
                ready = True
                logger.info("bot.consumer_ready")
            elif "[event] exited" in line:
                logger.warning("bot.consumer_exit_reported line=%s", line)
            elif line:
                logger.info("bot.consumer_stderr line=%s", line)

    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stderr_thread.start()

    try:
        for _ in range(READY_POLLS):
            if ready:
                break
            time.sleep(READY_POLL_SECONDS)
        if not ready:
            raise RuntimeError("Event consumer failed to become ready within 30s")
    except BaseException:
        shutdown_consumer(proc)
        raise

    return proc


def shutdown_consumer(proc: subprocess.Popen) -> None:
    """优雅关闭 consumer 进程及其子进程。"""
    import os
    import signal

    try:
        # Kill entire process group if possible
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    proc.stdin.close()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()
