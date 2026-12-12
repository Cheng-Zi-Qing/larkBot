from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from jobs.model import AlertKind, RunStatus, RunTrigger
from jobs.service import JobsService
from jobs.spec import JobSpec
from shared.result import Err, Ok
from tests.builders import T0, build_job, build_run_at
from tests.fakes.clock import FakeClock
from tests.fakes.history import InMemoryRunHistory
from tests.fakes.notifier import RecordingNotifier
from tests.fakes.runner import ScriptedCommandRunner
from tests.fakes.source import InMemoryJobsSource
from tests.fakes.state import InMemoryStateStore

HOUR = timedelta(hours=1)


@dataclass
class Harness:
    service: JobsService
    clock: FakeClock
    history: InMemoryRunHistory
    notifier: RecordingNotifier
    runner: ScriptedCommandRunner
    source: InMemoryJobsSource
    state: InMemoryStateStore
    deferred: list[Callable[[], object]]

    def run_deferred(self) -> None:
        pending, self.deferred[:] = list(self.deferred), []
        for task in pending:
            task()

    def kinds(self) -> list[AlertKind]:
        return [alert.kind for alert in self.notifier.sent]


def build_harness(*jobs: JobSpec, now: datetime = T0, timezone: str = "UTC") -> Harness:
    clock = FakeClock(now)
    history = InMemoryRunHistory()
    notifier = RecordingNotifier()
    runner = ScriptedCommandRunner(clock)
    state = InMemoryStateStore()
    source = InMemoryJobsSource(*(jobs or (build_job(),)), timezone=timezone)
    deferred: list[Callable[[], object]] = []
    ids = count(1)
    service = JobsService(
        source=source,
        history=history,
        notifier=notifier,
        runner=runner,
        state=state,
        clock=clock,
        new_run_id=lambda: f"run-{next(ids)}",
        submit=deferred.append,
    )
    return Harness(service, clock, history, notifier, runner, source, state, deferred)


def run_ok(harness: Harness, job_id: str = "job-a") -> None:
    harness.service.run_job(job_id, trigger=RunTrigger.SCHEDULE, scheduled_at=harness.clock.now())


def test_run_job_records_the_run_it_executed() -> None:
    harness = build_harness()

    result = harness.service.run_job("job-a", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert isinstance(result, Ok)
    assert result.value.run_id == "run-1"
    assert harness.history.runs == [result.value]


def test_run_job_for_unknown_job_is_an_error() -> None:
    harness = build_harness()

    result = harness.service.run_job("nope", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"
    assert harness.runner.calls == []


def test_failed_run_notifies_the_owner() -> None:
    harness = build_harness()
    harness.runner.queue(RunStatus.FAILED, "boom")

    run_ok(harness)

    assert harness.kinds() == [AlertKind.FAILURE]
    assert "boom" in harness.notifier.sent[0].text


def test_second_failure_is_quiet_but_recovery_is_reported() -> None:
    harness = build_harness()
    for status in (RunStatus.FAILED, RunStatus.FAILED, RunStatus.OK):
        harness.runner.queue(status)
        run_ok(harness)
        harness.clock.advance(HOUR)

    assert harness.kinds() == [AlertKind.FAILURE, AlertKind.RECOVERY]


def test_success_report_is_sent_when_the_job_asks_for_it() -> None:
    harness = build_harness(build_job(notify={"on_success": True}))
    harness.runner.queue(RunStatus.OK, "saved 12")

    run_ok(harness)

    assert harness.kinds() == [AlertKind.SUCCESS_REPORT]
    assert "saved 12" in harness.notifier.sent[0].text


def test_manual_run_always_reports_its_result() -> None:
    harness = build_harness()
    for status in (RunStatus.FAILED, RunStatus.FAILED, RunStatus.OK):
        harness.runner.queue(status)
        harness.service.run_job(
            "job-a", trigger=RunTrigger.MANUAL, scheduled_at=harness.clock.now()
        )
        harness.clock.advance(HOUR)

    assert harness.kinds() == [
        AlertKind.FAILURE,
        AlertKind.REPEAT_FAILURE,
        AlertKind.RECOVERY,
        AlertKind.SUCCESS_REPORT,
    ]


def test_manual_failure_is_reported_even_when_the_job_mutes_failures() -> None:
    harness = build_harness(build_job(notify={"on_failure": False}))
    harness.runner.queue(RunStatus.FAILED)

    harness.service.run_job("job-a", trigger=RunTrigger.MANUAL, scheduled_at=T0)

    assert harness.kinds() == [AlertKind.FAILURE]


def test_run_is_kept_even_when_the_notifier_fails() -> None:
    harness = build_harness()
    harness.notifier.failing = True
    harness.runner.queue(RunStatus.FAILED)

    result = harness.service.run_job("job-a", trigger=RunTrigger.SCHEDULE, scheduled_at=T0)

    assert isinstance(result, Ok)
    assert len(harness.history.runs) == 1


def test_job_counts_as_running_only_while_the_command_executes() -> None:
    harness = build_harness()
    observed: list[bool] = []
    harness.runner.during_run = lambda: observed.append(harness.service.is_running("job-a"))

    run_ok(harness)

    assert observed == [True]
    assert harness.service.is_running("job-a") is False


def test_skipped_overlap_is_recorded_and_alerted_once_per_hour() -> None:
    harness = build_harness()
    job = harness.source.current().jobs[0]

    harness.service.record_skip(job, status=RunStatus.SKIPPED_OVERLAP, scheduled_at=T0)
    harness.clock.advance(timedelta(minutes=10))
    harness.service.record_skip(job, status=RunStatus.SKIPPED_OVERLAP, scheduled_at=T0)

    assert [run.status for run in harness.history.runs] == [RunStatus.SKIPPED_OVERLAP] * 2
    assert harness.kinds() == [AlertKind.OVERLAP]


def test_missed_run_is_recorded_without_an_alert() -> None:
    harness = build_harness()
    job = harness.source.current().jobs[0]

    harness.service.record_skip(job, status=RunStatus.MISSED, scheduled_at=T0)

    assert harness.history.runs[0].status is RunStatus.MISSED
    assert harness.notifier.sent == []


def stalled_job() -> JobSpec:
    return build_job(expect_success_within=timedelta(hours=3))


def test_stall_alert_fires_once_after_the_window_without_success() -> None:
    harness = build_harness(stalled_job())
    harness.service.check_stalls(harness.clock.now())
    harness.clock.advance(timedelta(hours=3, minutes=1))

    harness.service.check_stalls(harness.clock.now())
    harness.service.check_stalls(harness.clock.now())

    assert harness.kinds() == [AlertKind.STALLED]


def test_stall_uses_the_last_recorded_success_as_baseline() -> None:
    harness = build_harness(stalled_job(), now=T0 + 10 * HOUR)
    harness.history.save(build_run_at(T0 + 9 * HOUR, run_id="old", status=RunStatus.OK))

    harness.service.check_stalls(harness.clock.now())

    assert harness.notifier.sent == []


def test_stall_alert_can_fire_again_after_a_success_in_between() -> None:
    harness = build_harness(stalled_job())
    harness.service.check_stalls(harness.clock.now())
    harness.clock.advance(timedelta(hours=4))
    harness.service.check_stalls(harness.clock.now())
    run_ok(harness)
    harness.clock.advance(timedelta(hours=4))

    harness.service.check_stalls(harness.clock.now())

    assert harness.kinds() == [AlertKind.STALLED, AlertKind.STALLED]


def test_stall_alert_is_retried_when_the_notifier_failed() -> None:
    harness = build_harness(stalled_job())
    harness.service.check_stalls(harness.clock.now())
    harness.clock.advance(timedelta(hours=4))
    harness.notifier.failing = True
    harness.service.check_stalls(harness.clock.now())
    harness.notifier.failing = False

    harness.service.check_stalls(harness.clock.now())

    assert harness.kinds() == [AlertKind.STALLED]


def test_digest_waits_for_the_configured_time_in_the_job_timezone() -> None:
    morning_utc = datetime(2026, 12, 11, 0, 59, tzinfo=UTC)
    harness = build_harness(now=morning_utc, timezone="Asia/Shanghai")

    harness.service.maybe_send_digest(morning_utc)
    assert harness.notifier.sent == []

    harness.service.maybe_send_digest(morning_utc + timedelta(minutes=2))
    assert harness.kinds() == [AlertKind.DIGEST]
    assert harness.notifier.sent[0].idempotency_key == "digest:2026-12-11"


def test_digest_is_sent_once_per_day() -> None:
    harness = build_harness(now=datetime(2026, 12, 11, 9, 30, tzinfo=UTC))

    harness.service.maybe_send_digest(harness.clock.now())
    harness.service.maybe_send_digest(harness.clock.now() + HOUR)
    harness.service.maybe_send_digest(harness.clock.now() + 24 * HOUR)

    assert harness.kinds() == [AlertKind.DIGEST, AlertKind.DIGEST]


def test_digest_is_retried_when_sending_failed() -> None:
    harness = build_harness(now=datetime(2026, 12, 11, 9, 30, tzinfo=UTC))
    harness.notifier.failing = True
    harness.service.maybe_send_digest(harness.clock.now())
    harness.notifier.failing = False

    harness.service.maybe_send_digest(harness.clock.now())

    assert harness.kinds() == [AlertKind.DIGEST]


def test_digest_covers_the_last_24_hours_only() -> None:
    harness = build_harness(now=datetime(2026, 12, 11, 9, 30, tzinfo=UTC))
    now = harness.clock.now()
    harness.history.save(build_run_at(now - 2 * HOUR, run_id="in", status=RunStatus.OK))
    harness.history.save(build_run_at(now - 25 * HOUR, run_id="out", status=RunStatus.OK))

    harness.service.maybe_send_digest(now)

    assert "成功 1 次" in harness.notifier.sent[0].text


def test_startup_notice_mentions_version_last_activity_and_missed_runs() -> None:
    clock_start = T0 + 5 * HOUR
    harness = build_harness(now=clock_start)
    harness.history.save(build_run_at(T0, run_id="r0", status=RunStatus.OK))
    harness.state.set("heartbeat_at", (T0 + 2 * HOUR).isoformat())
    harness = rebuild_after_history(harness)
    job = harness.source.current().jobs[0]
    harness.service.record_skip(job, status=RunStatus.MISSED, scheduled_at=T0 + 2 * HOUR)

    harness.service.startup_notice("0.2.0")

    [notice] = harness.notifier.sent
    assert notice.kind is AlertKind.STARTUP
    assert "0.2.0" in notice.text
    assert (T0 + 2 * HOUR).isoformat() in notice.text
    assert (T0 + timedelta(seconds=5)).isoformat() not in notice.text
    assert "job-a" in notice.text


def rebuild_after_history(old: Harness) -> Harness:
    ids = count(1)
    deferred: list[Callable[[], object]] = []
    service = JobsService(
        source=old.source,
        history=old.history,
        notifier=old.notifier,
        runner=old.runner,
        state=old.state,
        clock=old.clock,
        new_run_id=lambda: f"boot-{next(ids)}",
        submit=deferred.append,
    )
    return Harness(
        service, old.clock, old.history, old.notifier, old.runner, old.source, old.state, deferred
    )


def test_list_text_shows_every_job_with_state_and_last_result() -> None:
    harness = build_harness(
        build_job(id="a", name="Alpha"), build_job(id="b", name="Beta", enabled=False)
    )
    harness.history.save(build_run_at(T0 - HOUR, run_id="r", status=RunStatus.FAILED, job_id="a"))

    text = harness.service.list_text()

    assert "a" in text
    assert "Alpha" in text
    assert "failed" in text
    assert "暂停" in text
    assert "下次" in text


def test_list_text_without_jobs_says_so() -> None:
    harness = build_harness()
    harness.source.replace_jobs()

    assert "没有配置任何任务" in harness.service.list_text()


def test_job_text_shows_details_and_the_ten_latest_runs() -> None:
    harness = build_harness()
    for index in range(12):
        harness.history.save(
            build_run_at(T0 + HOUR * index, run_id=f"run-a{index:02d}", status=RunStatus.OK)
        )

    result = harness.service.job_text("job-a")

    assert isinstance(result, Ok)
    assert "Job A" in result.value
    assert "run-a11" in result.value
    assert "run-a02" in result.value
    assert "run-a01" not in result.value


def test_logs_text_returns_the_nth_latest_output() -> None:
    harness = build_harness()
    harness.history.save(build_run_at(T0, run_id="r0", status=RunStatus.OK, output_tail="first"))
    harness.history.save(
        build_run_at(T0 + HOUR, run_id="r1", status=RunStatus.OK, output_tail="second")
    )

    latest = harness.service.logs_text("job-a", nth=1)
    previous = harness.service.logs_text("job-a", nth=2)

    assert isinstance(latest, Ok)
    assert "second" in latest.value
    assert isinstance(previous, Ok)
    assert "first" in previous.value


def test_logs_text_beyond_history_is_a_coded_error() -> None:
    harness = build_harness()

    result = harness.service.logs_text("job-a", nth=1)

    assert isinstance(result, Err)
    assert result.code == "jobs.no_such_run"


@pytest.mark.parametrize("method", ["job_text", "pause", "resume", "run_now"])
def test_commands_on_unknown_jobs_return_the_unknown_job_error(method: str) -> None:
    harness = build_harness()

    result = getattr(harness.service, method)("ghost")

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"
    assert "ghost" in result.message


def test_logs_text_on_unknown_job_is_an_error() -> None:
    result = build_harness().service.logs_text("ghost", nth=1)

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"


def test_pause_and_resume_flip_the_enabled_flag() -> None:
    harness = build_harness()

    paused = harness.service.pause("job-a")
    assert isinstance(paused, Ok)
    assert harness.source.current().jobs[0].enabled is False

    resumed = harness.service.resume("job-a")
    assert isinstance(resumed, Ok)
    assert harness.source.current().jobs[0].enabled is True


def test_run_now_replies_immediately_and_runs_through_submit() -> None:
    harness = build_harness()

    reply = harness.service.run_now("job-a")

    assert isinstance(reply, Ok)
    assert "run_id=run-1" in reply.value
    assert harness.runner.calls == []

    harness.run_deferred()

    assert harness.runner.calls == [("job-a", "run-1", RunTrigger.MANUAL)]
    assert harness.kinds() == [AlertKind.SUCCESS_REPORT]


def test_run_now_refuses_a_job_that_is_already_running() -> None:
    harness = build_harness()
    replies: list[object] = []
    harness.runner.during_run = lambda: replies.append(harness.service.run_now("job-a"))

    run_ok(harness)

    [reply] = replies
    assert isinstance(reply, Err)
    assert reply.code == "jobs.already_running"


def test_digest_now_sends_even_if_the_scheduled_digest_went_out() -> None:
    harness = build_harness(now=datetime(2026, 12, 11, 9, 30, tzinfo=UTC))
    harness.service.maybe_send_digest(harness.clock.now())

    reply = harness.service.digest_now()

    assert isinstance(reply, Ok)
    assert harness.kinds() == [AlertKind.DIGEST, AlertKind.DIGEST]
    keys = {alert.idempotency_key for alert in harness.notifier.sent}
    assert len(keys) == 2


def test_digest_now_reports_a_failed_send() -> None:
    harness = build_harness()
    harness.notifier.failing = True

    reply = harness.service.digest_now()

    assert isinstance(reply, Err)
    assert reply.code == "jobs.notify_failed"


def test_config_invalid_notice_is_sent() -> None:
    harness = build_harness()

    harness.service.report_invalid_config(Err("jobs.invalid_spec", "jobs[0].timeout: bad"))

    [alert] = harness.notifier.sent
    assert alert.kind is AlertKind.CONFIG_INVALID
    assert "jobs[0].timeout" in alert.text


def test_skip_record_has_a_fresh_run_id_and_no_output() -> None:
    harness = build_harness()
    job = harness.source.current().jobs[0]

    harness.service.record_skip(job, status=RunStatus.MISSED, scheduled_at=T0 - HOUR)

    [run] = harness.history.runs
    assert run.run_id == "run-1"
    assert run.trigger is RunTrigger.SCHEDULE
    assert run.output_tail == ""
    assert run.exit_code is None
    assert run.scheduled_at == T0 - HOUR
    assert run.started_at == T0


def test_stall_baseline_is_the_recorded_last_success_even_on_the_first_check() -> None:
    harness = build_harness(stalled_job(), now=T0 + 10 * HOUR)
    harness.history.save(build_run_at(T0, run_id="old", status=RunStatus.OK))

    harness.service.check_stalls(harness.clock.now())

    assert harness.kinds() == [AlertKind.STALLED]


def test_each_job_gets_its_own_first_seen_baseline() -> None:
    first = build_job(id="a", expect_success_within=timedelta(hours=3))
    second = build_job(id="b", expect_success_within=timedelta(hours=3))
    harness = build_harness(first, second)
    harness.service.check_stalls(T0)
    harness.source.replace_jobs(first, second)
    harness.clock.advance(timedelta(hours=3, minutes=1))

    harness.service.check_stalls(harness.clock.now())

    assert sorted(alert.job_id or "" for alert in harness.notifier.sent) == ["a", "b"]


def test_digest_is_sent_at_exactly_the_configured_minute() -> None:
    harness = build_harness(now=datetime(2026, 12, 11, 9, 0, tzinfo=UTC))

    harness.service.maybe_send_digest(harness.clock.now())

    assert harness.kinds() == [AlertKind.DIGEST]


def test_manual_digest_key_is_prefixed_and_unique_per_moment() -> None:
    harness = build_harness()

    harness.service.digest_now()

    assert harness.notifier.sent[0].idempotency_key.startswith("digest:2026-12-11:manual:")


def test_manual_digest_confirms_with_a_short_message() -> None:
    assert build_harness().service.digest_now() == Ok("日报已发送")


def test_digest_lists_jobs_that_were_flagged_as_stalled() -> None:
    harness = build_harness(stalled_job(), now=datetime(2026, 12, 11, 9, 30, tzinfo=UTC))
    harness.service.check_stalls(harness.clock.now() - 4 * HOUR)
    harness.service.check_stalls(harness.clock.now())

    harness.service.maybe_send_digest(harness.clock.now())

    digest = next(a for a in harness.notifier.sent if a.kind is AlertKind.DIGEST)
    assert "疑似停摆" in digest.text


def test_invalid_config_notice_has_its_own_key_prefix() -> None:
    harness = build_harness()

    harness.service.report_invalid_config(Err("jobs.invalid_spec", "bad"))

    assert harness.notifier.sent[0].idempotency_key.startswith("config_invalid:")


def test_missing_run_message_names_the_job_and_position() -> None:
    result = build_harness().service.logs_text("job-a", nth=3)

    assert result == Err("jobs.no_such_run", "job-a 没有第 3 次运行记录")


def test_pause_and_resume_confirm_with_the_job_name() -> None:
    harness = build_harness()

    assert harness.service.pause("job-a") == Ok("已暂停 Job A")
    assert harness.service.resume("job-a") == Ok("已恢复 Job A")


def test_run_now_on_a_running_job_explains_why() -> None:
    harness = build_harness()
    replies: list[object] = []
    harness.runner.during_run = lambda: replies.append(harness.service.run_now("job-a"))

    run_ok(harness)

    assert replies == [Err("jobs.already_running", "job-a 正在运行，等它跑完再试")]


def test_failed_alert_delivery_is_logged_with_kind_and_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = build_harness()
    harness.notifier.failing = True
    harness.runner.queue(RunStatus.FAILED)

    run_ok(harness)

    assert "kind=failure code=jobs.notify_failed" in caplog.text


def test_heartbeat_is_persisted_at_most_once_a_minute() -> None:
    harness = build_harness()

    harness.service.beat(T0)
    harness.service.beat(T0 + timedelta(seconds=59))
    assert harness.state.get("heartbeat_at") == T0.isoformat()

    harness.service.beat(T0 + timedelta(seconds=60))
    assert harness.state.get("heartbeat_at") == (T0 + timedelta(seconds=60)).isoformat()
