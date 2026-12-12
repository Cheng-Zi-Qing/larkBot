from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime

from jobs.model import RunRecord, RunStatus, RunTrigger
from jobs.spec import JobSpec
from tests.fakes.clock import FakeClock


class ScriptedCommandRunner:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.during_run: Callable[[], None] = lambda: None
        self._outcomes: deque[tuple[RunStatus, str]] = deque()
        self.calls: list[tuple[str, str, RunTrigger]] = []

    def queue(self, status: RunStatus, output: str = "") -> None:
        self._outcomes.append((status, output))

    def run(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord:
        self.calls.append((job.id, run_id, trigger))
        self.during_run()
        status, output = self._outcomes.popleft() if self._outcomes else (RunStatus.OK, "")
        started = self._clock.now()
        return RunRecord(
            run_id=run_id,
            job_id=job.id,
            trigger=trigger,
            status=status,
            scheduled_at=scheduled_at,
            started_at=started,
            finished_at=started,
            exit_code=0 if status is RunStatus.OK else 1,
            output_tail=output,
        )
