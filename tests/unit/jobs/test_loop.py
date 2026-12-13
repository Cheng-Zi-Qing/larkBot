from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from jobs.loop import MISFIRE_GRACE, SchedulerLoop
from jobs.model import AlertKind, RunStatus, RunTrigger
from jobs.schedule import CronSchedule, IntervalSchedule
from jobs.service import JobsService
from jobs.spec import JobsFile, JobSpec
from shared.result import Result
from tests.builders import build_job, build_run_at
from tests.fakes.clock import FakeClock
from tests.fakes.history import InMemoryRunHistory
from tests.fakes.notifier import RecordingNotifier
from tests.fakes.process_groups import RecordingProcessGroups
from tests.fakes.runner import ScriptedCommandRunner
from tests.fakes.source import InMemoryJobsSource
from tests.fakes.state import InMemoryStateStore

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
NINE = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
EIGHT = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


class World:
    def __init__(self, *jobs: JobSpec, now: datetime) -> None:
        self.clock = FakeClock(now)
        self.history = InMemoryRunHistory()
        self.notifier = RecordingNotifier()
        self.runner = ScriptedCommandRunner(self.clock)
        self.state = InMemoryStateStore()
        self.groups = RecordingProcessGroups()
        self.source = InMemoryJobsSource(*jobs, timezone="UTC")
        ids = iter(range(1, 1000))
        self.service = JobsService(
            source=self.source,
            history=self.history,
            notifier=self.notifier,
            runner=self.runner,
            state=self.state,
            process_groups=self.groups,
            boot_id="boot-1",
            process_start=lambda group_id: None,
            clock=self.clock,
            new_run_id=lambda: f"run-{next(ids)}",
            submit=lambda task: task(),
        )
        self.loop = SchedulerLoop(
            source=self.source,
            history=self.history,
            service=self.service,
            clock=self.clock,
            submit=lambda task: task(),
            tick_seconds=0.01,
        )

    def tick(self) -> None:
        self.loop.tick(self.clock.now())

    def statuses(self) -> list[RunStatus]:
        return [run.status for run in self.history.runs]

    def triggers(self) -> list[RunTrigger]:
        return [run.trigger for run in self.history.runs]


def hourly(**fields: object) -> JobSpec:
    return build_job(**fields)


def test_job_runs_when_its_time_arrives_and_not_before() -> None:
    world = World(hourly(), now=NINE - 30 * MINUTE)
    world.tick()
    assert world.history.runs == []

    world.clock.set(NINE)
    world.tick()

    assert world.statuses() == [RunStatus.OK]
    assert world.triggers() == [RunTrigger.SCHEDULE]
    assert world.history.runs[0].scheduled_at == NINE


def test_job_is_not_run_twice_for_the_same_fire_time() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    world.tick()
    world.clock.set(NINE)
    world.tick()

    world.clock.advance(timedelta(seconds=15))
    world.tick()

    assert len(world.history.runs) == 1


def test_late_but_within_grace_runs_as_a_catchup_after_restart() -> None:
    world = World(hourly(), now=NINE + 5 * MINUTE)
    world.history.save(build_run_at(EIGHT, run_id="old", status=RunStatus.OK))

    world.tick()

    assert world.triggers()[-1] is RunTrigger.CATCHUP
    assert world.history.runs[-1].scheduled_at == NINE


def test_fire_past_the_grace_period_is_recorded_as_missed_not_run() -> None:
    world = World(hourly(), now=NINE + MISFIRE_GRACE + MINUTE)
    world.history.save(build_run_at(EIGHT, run_id="old", status=RunStatus.OK))

    world.tick()

    assert world.statuses()[-1] is RunStatus.MISSED
    assert world.runner.calls == []


def test_fire_exactly_at_the_grace_limit_still_runs() -> None:
    world = World(hourly(), now=NINE + MISFIRE_GRACE)
    world.history.save(build_run_at(EIGHT, run_id="old", status=RunStatus.OK))

    world.tick()

    assert len(world.runner.calls) == 1


def test_several_missed_fires_collapse_into_the_latest_one() -> None:
    world = World(hourly(), now=NINE + 5 * MINUTE)
    world.history.save(build_run_at(NINE - 4 * HOUR, run_id="old", status=RunStatus.OK))

    world.tick()

    new_runs = world.history.runs[1:]
    assert [run.scheduled_at for run in new_runs] == [NINE]
    assert len(world.runner.calls) == 1


def test_missed_job_without_history_starts_from_now() -> None:
    world = World(hourly(), now=NINE + 5 * MINUTE)

    world.tick()

    assert world.history.runs == []


def test_paused_jobs_do_not_run_and_resume_without_a_catchup_burst() -> None:
    world = World(hourly(enabled=False), now=NINE - MINUTE)
    world.tick()
    world.clock.set(NINE + 3 * HOUR + 5 * MINUTE)
    world.tick()
    assert world.history.runs == []

    world.source.set_enabled("job-a", enabled=True)
    world.tick()

    assert world.history.runs == []


def test_overlapping_fire_is_skipped_with_a_record() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    world.tick()
    world.clock.set(NINE)

    def tick_during_run() -> None:
        world.runner.during_run = lambda: None
        world.clock.advance(HOUR)
        world.tick()

    world.runner.during_run = tick_during_run
    world.tick()

    assert RunStatus.SKIPPED_OVERLAP in world.statuses()
    assert AlertKind.OVERLAP in [alert.kind for alert in world.notifier.sent]


def test_job_added_while_running_is_scheduled_from_now() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    world.tick()
    world.clock.set(NINE + 20 * MINUTE)
    world.source.replace_jobs(hourly(), build_job(id="job-b", schedule=hourly().schedule))
    world.tick()
    world.runner.calls.clear()

    world.clock.set(NINE + HOUR)
    world.tick()

    assert sorted(job_id for job_id, _, _ in world.runner.calls) == ["job-a", "job-b"]


def test_removed_job_stops_running() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    world.tick()
    world.source.replace_jobs()
    world.clock.set(NINE)

    world.tick()

    assert world.runner.calls == []


def test_changed_schedule_is_applied_from_the_next_tick() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    world.tick()
    world.source.replace_jobs(hourly(schedule=IntervalSchedule(10 * MINUTE)))
    world.clock.set(NINE - MINUTE + 10 * MINUTE)
    world.tick()
    world.clock.set(NINE + 20 * MINUTE)
    world.tick()

    assert len(world.runner.calls) == 1


def test_tick_checks_stalls_and_sends_the_daily_digest() -> None:
    job = hourly(expect_success_within=timedelta(hours=2))
    world = World(job, now=EIGHT + 59 * MINUTE)
    world.tick()

    for _ in range(4):
        world.clock.advance(HOUR)
        world.runner.queue(RunStatus.FAILED)
        world.tick()

    kinds = [alert.kind for alert in world.notifier.sent]
    assert AlertKind.STALLED in kinds
    assert AlertKind.DIGEST in kinds


class FlakySource:
    def __init__(self, inner: InMemoryJobsSource, clock: FakeClock) -> None:
        self._inner = inner
        self._clock = clock
        self._calls = 0

    def current(self) -> JobsFile:
        self._calls += 1
        self._clock.advance(timedelta(seconds=10))
        if self._calls == 1:
            raise RuntimeError("disk hiccup")
        return self._inner.current()

    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]:
        return self._inner.set_enabled(job_id, enabled=enabled)

    def remove(self, job_id: str) -> Result[str]:
        return self._inner.remove(job_id)

    def add(self, job_yaml: str) -> Result[None]:
        return self._inner.add(job_yaml)

    def replace(self, job_id: str, job_yaml: str) -> Result[str]:
        return self._inner.replace(job_id, job_yaml)


def test_run_forever_survives_a_failing_tick_and_stops_on_request() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    stop = threading.Event()
    loop = SchedulerLoop(
        source=FlakySource(world.source, world.clock),
        history=world.history,
        service=world.service,
        clock=world.clock,
        submit=lambda task: task(),
        tick_seconds=0.001,
    )
    world.runner.during_run = stop.set

    loop.run_forever(stop)

    assert len(world.runner.calls) == 1


def test_every_tick_records_a_heartbeat() -> None:
    world = World(hourly(), now=NINE - MINUTE)

    world.tick()

    assert world.state.get("heartbeat_at") == (NINE - MINUTE).isoformat()


def test_an_interrupted_run_still_counts_as_the_handled_fire_after_a_restart() -> None:
    world = World(hourly(), now=NINE + 5 * MINUTE)
    world.history.save(
        build_run_at(NINE, run_id="interrupted", status=RunStatus.CRASHED, output_tail="x")
    )

    world.tick()

    assert world.runner.calls == []
    assert [run.status for run in world.history.runs] == [RunStatus.CRASHED]


def test_changing_only_the_timezone_resets_the_next_fire() -> None:
    world = World(build_job(schedule=CronSchedule("0 9 * * *")), now=NINE - HOUR)
    world.tick()
    world.source.file = world.source.file.model_copy(update={"timezone": "Asia/Shanghai"})
    world.clock.set(NINE)

    world.tick()

    assert world.runner.calls == []


def test_a_fire_that_is_still_queued_blocks_the_next_fire_of_the_same_job() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    queued: list[object] = []
    loop = SchedulerLoop(
        source=world.source,
        history=world.history,
        service=world.service,
        clock=world.clock,
        submit=queued.append,
        tick_seconds=0.01,
    )
    loop.tick(world.clock.now())
    world.clock.set(NINE)
    loop.tick(world.clock.now())
    world.clock.set(NINE + HOUR)

    loop.tick(world.clock.now())

    assert len(queued) == 1
    assert world.statuses() == [RunStatus.SKIPPED_OVERLAP]


def test_a_fire_while_the_service_is_closing_records_and_alerts_nothing() -> None:
    world = World(hourly(), now=NINE - MINUTE)
    loop = world.loop
    loop.tick(world.clock.now())
    world.service.begin_closing()
    world.clock.set(NINE)

    loop.tick(world.clock.now())

    assert world.history.runs == []
    assert [alert.kind for alert in world.notifier.sent if alert.kind is not AlertKind.DIGEST] == []
