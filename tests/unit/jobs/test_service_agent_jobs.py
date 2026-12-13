from __future__ import annotations

from collections.abc import Callable
from itertools import count

from jobs.agent_runner import AgentJobRunner, RunnerByType
from jobs.model import AlertKind, RunStatus, RunTrigger
from jobs.service import JobsService
from shared.result import Ok
from tests.builders import T0, build_agent_job
from tests.fakes.agent_session import ScriptedAgentSession
from tests.fakes.clock import FakeClock
from tests.fakes.history import InMemoryRunHistory
from tests.fakes.notifier import RecordingNotifier
from tests.fakes.process_groups import RecordingProcessGroups
from tests.fakes.runner import ScriptedCommandRunner
from tests.fakes.source import InMemoryJobsSource
from tests.fakes.state import InMemoryStateStore


def build(
    session: ScriptedAgentSession, **job_fields: object
) -> tuple[
    JobsService,
    InMemoryRunHistory,
    RecordingNotifier,
    RecordingProcessGroups,
    list[Callable[[], object]],
]:
    clock = FakeClock(T0)
    history = InMemoryRunHistory()
    notifier = RecordingNotifier()
    groups = RecordingProcessGroups()
    deferred: list[Callable[[], object]] = []
    ids = count(1)
    service = JobsService(
        source=InMemoryJobsSource(build_agent_job(**job_fields), timezone="UTC"),
        history=history,
        notifier=notifier,
        runner=RunnerByType(
            command=ScriptedCommandRunner(clock), agent=AgentJobRunner(session=session, clock=clock)
        ),
        state=InMemoryStateStore(),
        process_groups=groups,
        boot_id="boot-1",
        process_start=lambda _: None,
        clock=clock,
        new_run_id=lambda: f"run-{next(ids)}",
        submit=deferred.append,
    )
    return service, history, notifier, groups, deferred


def test_an_agent_run_is_marked_running_without_a_process_group() -> None:
    session = ScriptedAgentSession(Ok("结果"))
    service, history, _, _, _ = build(session)
    seen: list[tuple[int | None, str | None]] = []
    session.during_run = lambda cancel: seen.append(
        (history.groups["run-1"], history.leaders["run-1"])
    )

    service.run_job("job-a", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert seen == [(None, None)]
    assert [run.status for run in history.recent("job-a", limit=5)] == [RunStatus.OK]


def test_interrupting_an_agent_run_terminates_no_process_group() -> None:
    session = ScriptedAgentSession(Ok("结果"))
    service, history, _, groups, _ = build(session)
    session.during_run = lambda cancel: service.interrupt_running()

    service.run_job("job-a", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert groups.terminated == []
    assert [run.status for run in history.recent("job-a", limit=5)] == [RunStatus.INTERRUPTED]


def test_a_manual_run_always_sends_the_agent_result() -> None:
    session = ScriptedAgentSession(Ok("结果"))
    service, _, notifier, _, deferred = build(session, notify={"on_result": "never"})

    service.run_now("job-a")
    for task in deferred:
        task()

    assert AlertKind.AGENT_RESULT in [alert.kind for alert in notifier.sent]
    assert AlertKind.SUCCESS_REPORT not in [alert.kind for alert in notifier.sent]


def test_a_scheduled_quiet_agent_run_sends_nothing() -> None:
    service, _, notifier, _, _ = build(ScriptedAgentSession(Ok("NO_UPDATE")))

    service.run_job("job-a", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert notifier.sent == []
