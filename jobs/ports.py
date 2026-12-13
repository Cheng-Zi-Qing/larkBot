from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol

from jobs.model import AgentRequest, Alert, RunningRun, RunRecord, RunTrigger
from jobs.spec import JobsFile, JobSpec
from shared.result import Result


class RunHistory(Protocol):
    def save(self, run: RunRecord) -> None: ...

    def recent(self, job_id: str, *, limit: int) -> list[RunRecord]: ...

    def since(self, started_after: datetime) -> list[RunRecord]: ...

    def last_scheduled_at(self, job_id: str) -> datetime | None: ...

    def last_success_at(self, job_id: str) -> datetime | None: ...

    def save_running(
        self,
        run: RunRecord,
        *,
        process_group_id: int | None,
        boot_id: str | None = None,
        leader_started: str | None = None,
    ) -> None: ...

    def running_runs(self) -> list[RunningRun]: ...


class FailureWatcher(Protocol):
    def first_failure(self, job: JobSpec, run: RunRecord, *, timezone: str) -> None: ...


class StateStore(Protocol):
    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...


class Notifier(Protocol):
    def send(self, alert: Alert) -> Result[None]: ...


class CommandRunner(Protocol):
    def run(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        on_start: Callable[[int | None], None],
    ) -> RunRecord: ...


class AgentSession(Protocol):
    def run(self, request: AgentRequest, *, cancel: threading.Event) -> Result[str]: ...


class ProcessGroups(Protocol):
    def terminate(self, process_group_ids: Sequence[int]) -> None: ...


class JobsSource(Protocol):
    def current(self) -> JobsFile: ...

    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]: ...

    def remove(self, job_id: str) -> Result[str]: ...

    def add(self, job_yaml: str) -> Result[None]: ...

    def replace(self, job_id: str, job_yaml: str) -> Result[str]: ...


class HealthPinger(Protocol):
    def ping(self) -> None: ...


class Clock(Protocol):
    def now(self) -> datetime: ...
