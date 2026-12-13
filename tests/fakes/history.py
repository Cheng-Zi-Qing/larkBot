from __future__ import annotations

from datetime import datetime

from jobs.model import RunningRun, RunRecord, RunStatus


class InMemoryRunHistory:
    def __init__(self) -> None:
        self.runs: list[RunRecord] = []
        self.groups: dict[str, int | None] = {}
        self.boots: dict[str, str | None] = {}
        self.leaders: dict[str, str | None] = {}

    def save(self, run: RunRecord) -> None:
        self.runs = [existing for existing in self.runs if existing.run_id != run.run_id]
        self.runs.append(run)
        self.groups.pop(run.run_id, None)
        self.boots.pop(run.run_id, None)
        self.leaders.pop(run.run_id, None)

    def save_running(
        self,
        run: RunRecord,
        *,
        process_group_id: int | None,
        boot_id: str | None = None,
        leader_started: str | None = None,
    ) -> None:
        self.save(run)
        self.groups[run.run_id] = process_group_id
        self.boots[run.run_id] = boot_id
        self.leaders[run.run_id] = leader_started

    def running_runs(self) -> list[RunningRun]:
        return [
            RunningRun(
                run,
                self.groups.get(run.run_id),
                self.boots.get(run.run_id),
                self.leaders.get(run.run_id),
            )
            for run in self.runs
            if run.status is RunStatus.RUNNING
        ]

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
