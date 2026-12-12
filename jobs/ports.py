from __future__ import annotations

from datetime import datetime
from typing import Protocol

from jobs.model import Alert, RunRecord, RunTrigger
from jobs.spec import JobsFile, JobSpec
from shared.result import Result


class RunHistory(Protocol):
    def save(self, run: RunRecord) -> None: ...

    def recent(self, job_id: str, *, limit: int) -> list[RunRecord]: ...

    def since(self, started_after: datetime) -> list[RunRecord]: ...

    def last_scheduled_at(self, job_id: str) -> datetime | None: ...

    def last_success_at(self, job_id: str) -> datetime | None: ...

    def last_activity_at(self) -> datetime | None: ...


class Notifier(Protocol):
    def send(self, alert: Alert) -> Result[None]: ...


class CommandRunner(Protocol):
    def run(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord: ...


class JobsSource(Protocol):
    def current(self) -> JobsFile: ...

    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]: ...


class Clock(Protocol):
    def now(self) -> datetime: ...
