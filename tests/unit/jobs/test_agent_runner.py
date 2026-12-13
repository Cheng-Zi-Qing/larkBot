from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from jobs.agent_runner import AgentJobRunner, RunnerByType, fit_output
from jobs.model import OUTPUT_TAIL_BYTES, AgentRequest, RunStatus, RunTrigger
from shared.result import Err, Ok
from tests.builders import T0, build_agent_job, build_job
from tests.fakes.agent_session import ScriptedAgentSession
from tests.fakes.clock import FakeClock
from tests.fakes.runner import ScriptedCommandRunner


def runner(session: ScriptedAgentSession, clock: FakeClock | None = None) -> AgentJobRunner:
    return AgentJobRunner(session=session, clock=clock or FakeClock(T0))


def run(agent_runner: AgentJobRunner, **job_fields: object) -> tuple[object, list[int | None]]:
    started: list[int | None] = []
    record = agent_runner.run(
        build_agent_job(**job_fields),
        run_id="run-7",
        trigger=RunTrigger.SCHEDULE,
        scheduled_at=T0,
        on_start=started.append,
    )
    return record, started


def test_a_successful_agent_run_records_its_answer() -> None:
    clock = FakeClock(T0)
    session = ScriptedAgentSession(Ok("## 今日\n- 周会"))
    session.during_run = lambda cancel: clock.advance(timedelta(seconds=40))

    record, started = run(
        runner(session, clock), persona="analyst", allow_write=("create_doc",), max_rounds=5
    )

    assert started == [None]
    assert record.status is RunStatus.OK  # type: ignore[attr-defined]
    assert record.output_tail == "## 今日\n- 周会"  # type: ignore[attr-defined]
    assert record.exit_code is None  # type: ignore[attr-defined]
    assert record.duration_seconds == 40  # type: ignore[attr-defined]
    assert session.requests == [
        AgentRequest(
            job_id="job-a",
            run_id="run-7",
            persona="analyst",
            prompt="汇总今天的日程",
            allow_write=("create_doc",),
            max_rounds=5,
        )
    ]


def test_a_failed_agent_run_records_its_error_code() -> None:
    session = ScriptedAgentSession(Err("jobs.agent_rounds_exceeded", "超过 15 轮还没完成"))

    record, _ = run(runner(session))

    assert record.status is RunStatus.FAILED  # type: ignore[attr-defined]
    assert record.output_tail == "jobs.agent_rounds_exceeded: 超过 15 轮还没完成"  # type: ignore[attr-defined]


def test_an_agent_run_past_its_timeout_is_cancelled_and_recorded_as_timeout() -> None:
    session = ScriptedAgentSession(Err("jobs.agent_cancelled", "已取消"))
    saw_cancel: list[bool] = []
    session.during_run = lambda cancel: saw_cancel.append(cancel.wait(5))

    record, _ = run(runner(session), timeout=timedelta(milliseconds=50))

    assert saw_cancel == [True]
    assert record.status is RunStatus.TIMEOUT  # type: ignore[attr-defined]
    assert "没有完成，已停止" in record.output_tail  # type: ignore[attr-defined]


def test_cancel_all_stops_running_agents_without_calling_it_a_timeout() -> None:
    agent_runner = runner(ScriptedAgentSession(Err("jobs.agent_cancelled", "已取消")))
    entered = threading.Event()
    saw_cancel: list[bool] = []

    def wait_for_cancel(cancel: threading.Event) -> None:
        entered.set()
        saw_cancel.append(cancel.wait(5))

    agent_runner._session.during_run = wait_for_cancel  # type: ignore[attr-defined]
    results: list[object] = []
    worker = threading.Thread(target=lambda: results.append(run(agent_runner)[0]))
    worker.start()
    assert entered.wait(5)

    agent_runner.cancel_all()
    worker.join(5)

    assert saw_cancel == [True]
    assert results[0].status is RunStatus.FAILED  # type: ignore[attr-defined]


def test_a_refused_start_does_not_call_the_agent() -> None:
    session = ScriptedAgentSession()

    def refuse(_: int | None) -> None:
        raise RuntimeError("closing")

    with pytest.raises(RuntimeError):
        runner(session).run(
            build_agent_job(),
            run_id="r",
            trigger=RunTrigger.MANUAL,
            scheduled_at=T0,
            on_start=refuse,
        )

    assert session.requests == []


def test_jobs_go_to_the_runner_of_their_type() -> None:
    clock = FakeClock(T0)
    command = ScriptedCommandRunner(clock)
    command.queue(RunStatus.OK, "cmd")
    session = ScriptedAgentSession(Ok("agent"))
    by_type = RunnerByType(command=command, agent=runner(session, clock))

    outputs = [
        by_type.run(
            job,
            run_id=f"r{index}",
            trigger=RunTrigger.SCHEDULE,
            scheduled_at=T0,
            on_start=lambda _: None,
        ).output_tail
        for index, job in enumerate([build_job(), build_agent_job()])
    ]

    assert outputs == ["cmd", "agent"]
    assert len(command.calls) == 1
    assert len(session.requests) == 1


def test_a_long_answer_is_cut_to_the_stored_size() -> None:
    long = "长" * OUTPUT_TAIL_BYTES

    fitted = fit_output(long)

    assert len(fitted.encode()) <= OUTPUT_TAIL_BYTES
    assert fitted.endswith("已截断）")
    assert fit_output("短") == "短"
