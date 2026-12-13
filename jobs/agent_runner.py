from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime

from jobs.model import OUTPUT_TAIL_BYTES, AgentRequest, RunRecord, RunStatus, RunTrigger
from jobs.ports import AgentSession, Clock, CommandRunner
from jobs.spec import JobSpec
from shared.errors import InvariantError
from shared.result import Err, Ok, Result

TRUNCATED_SUFFIX = "\n…（结果超过 64KB，已截断）"


class AgentJobRunner:
    def __init__(self, *, session: AgentSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock
        self._lock = threading.Lock()
        self._cancels: dict[str, threading.Event] = {}

    def run(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        on_start: Callable[[int | None], None],
    ) -> RunRecord:
        if job.prompt is None:
            raise InvariantError(f"agent job {job.id} has no prompt")
        started_at = self._clock.now()
        cancel = threading.Event()
        timed_out = threading.Event()
        with self._lock:
            self._cancels[run_id] = cancel
        timer = threading.Timer(job.timeout.total_seconds(), _expire, args=(timed_out, cancel))
        timer.daemon = True
        try:
            on_start(None)
            timer.start()
            result = self._session.run(_request(job, run_id=run_id), cancel=cancel)
        finally:
            timer.cancel()
            with self._lock:
                self._cancels.pop(run_id, None)
        status, output = _outcome(result, timed_out=timed_out.is_set(), job=job)
        return RunRecord(
            run_id=run_id,
            job_id=job.id,
            trigger=trigger,
            status=status,
            scheduled_at=scheduled_at,
            started_at=started_at,
            finished_at=max(self._clock.now(), started_at),
            exit_code=None,
            output_tail=fit_output(output),
        )

    def cancel_all(self) -> None:
        with self._lock:
            cancels = list(self._cancels.values())
        for cancel in cancels:
            cancel.set()


class RunnerByType:
    def __init__(self, *, command: CommandRunner, agent: CommandRunner) -> None:
        self._command = command
        self._agent = agent

    def run(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        on_start: Callable[[int | None], None],
    ) -> RunRecord:
        runner = self._agent if job.is_agent else self._command
        return runner.run(
            job, run_id=run_id, trigger=trigger, scheduled_at=scheduled_at, on_start=on_start
        )


def fit_output(output: str) -> str:
    encoded = output.encode()
    if len(encoded) <= OUTPUT_TAIL_BYTES:
        return output
    room = OUTPUT_TAIL_BYTES - len(TRUNCATED_SUFFIX.encode())
    return encoded[:room].decode(errors="ignore") + TRUNCATED_SUFFIX


def _request(job: JobSpec, *, run_id: str) -> AgentRequest:
    return AgentRequest(
        job_id=job.id,
        run_id=run_id,
        persona=job.persona,
        prompt=job.prompt or "",
        allow_write=tuple(job.allow_write),
        max_rounds=job.max_rounds,
        write_targets=job.write_targets,
        allow_web=job.allow_web,
    )


def _expire(timed_out: threading.Event, cancel: threading.Event) -> None:
    timed_out.set()
    cancel.set()


def _outcome(result: Result[str], *, timed_out: bool, job: JobSpec) -> tuple[RunStatus, str]:
    if timed_out:
        return RunStatus.TIMEOUT, f"超过 {job.timeout} 没有完成，已停止"
    if isinstance(result, Err):
        return RunStatus.FAILED, f"{result.code}: {result.message}"
    if isinstance(result, Ok):
        return RunStatus.OK, result.value
    raise InvariantError(f"unexpected agent result {result!r}")
