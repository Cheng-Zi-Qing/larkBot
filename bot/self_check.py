from __future__ import annotations

import json
import logging
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import llm
from shared.result import Err

STATUS_TIMEOUT_SECONDS = 30
STDERR_EXCERPT_CHARS = 200
LARK_IDENTITIES = ("bot", "user")
STATUS_ARGV = ("lark-cli", "auth", "status", "--json", "--verify")
THREAD_NAME = "self-check"

logger = logging.getLogger(__name__)

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class CheckFailure:
    check: str
    detail: str


type Check = Callable[[], list[CheckFailure]]


def lark_identities(run: CommandExecutor = subprocess.run) -> list[CheckFailure]:
    try:
        completed = run(
            list(STATUS_ARGV),
            capture_output=True,
            text=True,
            timeout=STATUS_TIMEOUT_SECONDS,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        return [CheckFailure("lark_cli", f"{type(error).__name__}: {error}")]
    try:
        status = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return [CheckFailure("lark_cli", completed.stderr[:STDERR_EXCERPT_CHARS] or "无输出")]
    identities = status.get("identities") if isinstance(status, dict) else None
    return [
        failure
        for name in LARK_IDENTITIES
        if (failure := _identity_failure(name, _entry(identities, name))) is not None
    ]


def _entry(identities: object, name: str) -> Any:
    return identities.get(name) if isinstance(identities, dict) else None


def _identity_failure(name: str, identity: Any) -> CheckFailure | None:
    if isinstance(identity, dict) and identity.get("available") is True:
        return None
    detail = identity.get("message") if isinstance(identity, dict) else None
    return CheckFailure(f"lark_cli.{name}", str(detail or "没有这个身份"))


def llm_reachable(probe: Callable[[], object] = llm.probe) -> list[CheckFailure]:
    outcome = probe()
    if isinstance(outcome, Err):
        return [CheckFailure("llm", f"{outcome.code}: {outcome.message}")]
    return []


DEFAULT_CHECKS: tuple[Check, ...] = (lark_identities, llm_reachable)


def run_checks(checks: Sequence[Check]) -> list[CheckFailure]:
    failures: list[CheckFailure] = []
    for check in checks:
        try:
            failures.extend(check())
        except Exception as error:
            logger.exception("bot.self_check_crashed check=%s", getattr(check, "__name__", check))
            failures.append(CheckFailure(getattr(check, "__name__", "check"), repr(error)))
    return failures


def failure_text(failures: Sequence[CheckFailure]) -> str:
    lines = "\n".join(f"- {failure.check}：{failure.detail}" for failure in failures)
    return (
        "⚠️ 启动自检没通过，下面这些功能可能用不了：\n"
        f"{lines}\n"
        "lark-cli 的问题在那台 Mac 上运行 `lark-cli auth status` 查看；\n"
        "LLM 的问题检查 .env 里的 key 和模型名。"
    )


def report(failures: Sequence[CheckFailure], *, alert: Callable[[str], None]) -> None:
    if not failures:
        logger.info("bot.self_check_passed")
        return
    for failure in failures:
        logger.error("bot.self_check_failed check=%s detail=%s", failure.check, failure.detail)
    alert(failure_text(failures))


def run_once(*, alert: Callable[[str], None], checks: Sequence[Check] = DEFAULT_CHECKS) -> None:
    report(run_checks(checks), alert=alert)


def start_in_background(*, alert: Callable[[str], None]) -> threading.Thread:
    thread = threading.Thread(
        target=run_once, kwargs={"alert": alert}, name=THREAD_NAME, daemon=True
    )
    thread.start()
    return thread
