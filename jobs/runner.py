from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO

from dotenv import dotenv_values

from jobs.model import OUTPUT_TAIL_BYTES, RunRecord, RunStatus, RunTrigger
from jobs.ports import Clock
from jobs.spec import JobSpec

INHERITED_ENV_NAMES = ("PATH", "HOME", "LANG")
DEFAULT_SHELL = "/bin/zsh"
KILL_GRACE_SECONDS = 5
PUMP_JOIN_SECONDS = 5
READ_CHUNK_BYTES = 8192
LOG_RETENTION = timedelta(days=30)
LOG_SUFFIX = ".log"


class SubprocessCommandRunner:
    def __init__(
        self,
        *,
        log_dir: Path,
        clock: Clock,
        parent_env: Mapping[str, str],
        shell_path: str = DEFAULT_SHELL,
    ) -> None:
        self._log_dir = log_dir
        self._clock = clock
        self._parent_env = parent_env
        self._shell_path = shell_path

    def run(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        on_start: Callable[[int], None],
    ) -> RunRecord:
        started_at = self._clock.now()
        job_log_dir = self._log_dir / job.id
        status, exit_code, output_tail = asyncio.run(
            self._execute(job, log_path=job_log_dir / f"{run_id}{LOG_SUFFIX}", on_start=on_start)
        )
        _remove_expired_logs(job_log_dir, now=self._clock.now())
        return RunRecord(
            run_id=run_id,
            job_id=job.id,
            trigger=trigger,
            status=status,
            scheduled_at=scheduled_at,
            started_at=started_at,
            finished_at=max(self._clock.now(), started_at),
            exit_code=exit_code,
            output_tail=output_tail,
        )

    async def _execute(
        self, job: JobSpec, *, log_path: Path, on_start: Callable[[int], None]
    ) -> tuple[RunStatus, int | None, str]:
        env_file = _expand(job.env_file)
        if env_file is not None and not Path(env_file).is_file():
            return RunStatus.CRASHED, None, f"env_file not found: {env_file}"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_file = log_path.open("wb")
        except OSError as error:
            return RunStatus.CRASHED, None, _describe(error)
        with log_file:
            return await self._spawn_and_wait(job, log_file=log_file, on_start=on_start)

    async def _spawn_and_wait(
        self, job: JobSpec, *, log_file: IO[bytes], on_start: Callable[[int], None]
    ) -> tuple[RunStatus, int | None, str]:
        try:
            process = await asyncio.create_subprocess_exec(
                *self._argv(job),
                cwd=_expand(job.cwd),
                env=self._environment(job),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as error:
            return RunStatus.CRASHED, None, _describe(error)
        try:
            on_start(process.pid)
        except Exception as error:
            _signal_group(process.pid, signal.SIGKILL)
            await process.wait()
            return RunStatus.CRASHED, None, _describe(error)
        tail = _TailBuffer()
        pump = asyncio.create_task(_pump_output(process.stdout, log_file, tail))
        status, exit_code = await _wait(process, job.timeout)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(pump, PUMP_JOIN_SECONDS)
        return status, exit_code, tail.text()

    def _argv(self, job: JobSpec) -> list[str]:
        if job.shell is not None:
            return [self._shell_path, "-c", job.shell]
        return [_expand(argument) or argument for argument in job.command or ()]

    def _environment(self, job: JobSpec) -> dict[str, str]:
        environment = {
            name: self._parent_env[name] for name in INHERITED_ENV_NAMES if name in self._parent_env
        }
        if job.env_file is not None:
            file_values = dotenv_values(_expand(job.env_file))
            environment.update({k: v for k, v in file_values.items() if v is not None})
        environment.update(job.env)
        return environment


class _TailBuffer:
    def __init__(self) -> None:
        self._bytes = bytearray()

    def add(self, chunk: bytes) -> None:
        self._bytes.extend(chunk)
        del self._bytes[:-OUTPUT_TAIL_BYTES]

    def text(self) -> str:
        text = bytes(self._bytes).decode(errors="replace")
        if len(text.encode()) > OUTPUT_TAIL_BYTES:
            return text.encode()[-OUTPUT_TAIL_BYTES:].decode(errors="ignore")
        return text


async def _pump_output(
    stream: asyncio.StreamReader | None, log_file: IO[bytes], tail: _TailBuffer
) -> None:
    if stream is None:
        return
    while chunk := await stream.read(READ_CHUNK_BYTES):
        log_file.write(chunk)
        log_file.flush()
        tail.add(chunk)


async def _wait(
    process: asyncio.subprocess.Process, timeout: timedelta
) -> tuple[RunStatus, int | None]:
    try:
        exit_code = await asyncio.wait_for(process.wait(), timeout.total_seconds())
    except TimeoutError:
        await _kill_group(process)
        return RunStatus.TIMEOUT, None
    return (RunStatus.OK if exit_code == 0 else RunStatus.FAILED), exit_code


async def _kill_group(process: asyncio.subprocess.Process) -> None:
    _signal_group(process.pid, signal.SIGTERM)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), KILL_GRACE_SECONDS)
    _signal_group(process.pid, signal.SIGKILL)
    await process.wait()


def _signal_group(group_id: int, signal_number: signal.Signals) -> None:
    try:
        os.killpg(group_id, signal_number)
    except ProcessLookupError:
        return


def _remove_expired_logs(job_log_dir: Path, *, now: datetime) -> None:
    cutoff = (now - LOG_RETENTION).timestamp()
    for log_file in job_log_dir.glob(f"*{LOG_SUFFIX}"):
        if log_file.stat().st_mtime < cutoff:
            log_file.unlink()


def _expand(path: str | None) -> str | None:
    if path is None or not path.startswith("~"):
        return path
    return os.path.expanduser(path)


def _describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"
