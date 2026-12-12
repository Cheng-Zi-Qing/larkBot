from __future__ import annotations

from datetime import datetime

from jobs.model import RunRecord, RunStatus


class InMemoryRunHistory:
    def __init__(self) -> None:
        self.runs: list[RunRecord] = []

    def save(self, run: RunRecord) -> None:
        self.runs.append(run)

    def recent(self, job_id: str, *, limit: int) -> list[RunRecord]:
        if limit < 1:
            raise ValueError(f"limit must be positive, got {limit}")
        own = [run for run in self.runs if run.job_id == job_id]
        return sorted(own, key=lambda run: run.started_at, reverse=True)[:limit]

    def since(self, started_after: datetime) -> list[RunRecord]:
        return [run for run in self.runs if run.started_at >= started_after]

    def last_scheduled_at(self, job_id: str) -> datetime | None:
        times = [run.scheduled_at for run in self.runs if run.job_id == job_id]
        return max(times, default=None)

    def last_success_at(self, job_id: str) -> datetime | None:
        times = [
            run.finished_at
            for run in self.runs
            if run.job_id == job_id and run.status is RunStatus.OK
        ]
        return max(times, default=None)

    def last_activity_at(self) -> datetime | None:
        return max((run.finished_at for run in self.runs), default=None)
