from __future__ import annotations

from collections.abc import Callable

from jobs.service import JobsService
from shared.result import Err, Result

DISABLED_REPLY = "定时任务未启用"
LOGS_USAGE = "用法: /logs <id> [n]"
MAX_LOGS_ARGUMENTS = 2


class _Installed:
    service: JobsService | None = None


def install(service: JobsService | None) -> None:
    _Installed.service = service


def reply_for(text: str) -> str | None:
    words = text.strip().lower().split()
    if not words or words[0] not in _COMMANDS:
        return None
    service = _Installed.service
    if service is None:
        return DISABLED_REPLY
    return _COMMANDS[words[0]](service, words[1:])


def _text_of(result: Result[str]) -> str:
    return result.message if isinstance(result, Err) else result.value


def _with_job_id(
    usage: str, action: Callable[[JobsService, str], Result[str]]
) -> Callable[[JobsService, list[str]], str]:
    def run(service: JobsService, arguments: list[str]) -> str:
        if len(arguments) != 1:
            return usage
        return _text_of(action(service, arguments[0]))

    return run


def _list(service: JobsService, arguments: list[str]) -> str:
    return service.list_text()


def _logs(service: JobsService, arguments: list[str]) -> str:
    nth = _parse_nth(arguments[1:])
    if not arguments or len(arguments) > MAX_LOGS_ARGUMENTS or nth is None:
        return LOGS_USAGE
    return _text_of(service.logs_text(arguments[0], nth=nth))


def _parse_nth(extra_arguments: list[str]) -> int | None:
    if not extra_arguments:
        return 1
    return int(extra_arguments[0]) if extra_arguments[0].isdecimal() else None


def _digest(service: JobsService, arguments: list[str]) -> str:
    return _text_of(service.digest_now())


_COMMANDS: dict[str, Callable[[JobsService, list[str]], str]] = {
    "/jobs": _list,
    "/job": _with_job_id("用法: /job <id>", JobsService.job_text),
    "/logs": _logs,
    "/run": _with_job_id("用法: /run <id>", JobsService.run_now),
    "/pause": _with_job_id("用法: /pause <id>", JobsService.pause),
    "/resume": _with_job_id("用法: /resume <id>", JobsService.resume),
    "/digest": _digest,
}
