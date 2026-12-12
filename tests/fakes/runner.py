from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime

from jobs.model import RunRecord, RunStatus, RunTrigger
from jobs.spec import JobSpec
from tests.fakes.clock import FakeClock

FAKE_PROCESS_GROUP_BASE = 5000


class ScriptedCommandRunner:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.before_start: Callable[[], None] = lambda: None
        self.during_run: Callable[[], None] = lambda: None
        self.error: Exception | None = None
        self._outcomes: deque[tuple[RunStatus, str]] = deque()
        self.calls: list[tuple[str, str, RunTrigger]] = []

    def queue(self, status: RunStatus, output: str = "") -> None:
        self._outcomes.append((status, output))

    def run(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        on_start: Callable[[int], None],
    ) -> RunRecord:
        self.calls.append((job.id, run_id, trigger))
        self.before_start()
        on_start(FAKE_PROCESS_GROUP_BASE + len(self.calls))
        self.during_run()
        if self.error is not None:
            raise self.error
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
