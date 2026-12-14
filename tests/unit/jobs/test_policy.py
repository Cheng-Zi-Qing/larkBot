from __future__ import annotations

from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.cards import describe_downtime
from jobs.model import Alert, AlertKind, RunRecord, RunStatus, RunTrigger
from jobs.policy import (
    OVERLAP_ALERT_INTERVAL,
    SUCCESS_REPORT_LINES,
    build_digest,
    build_startup_notice,
    decide_run_alerts,
    decide_stall_alert,
)
from tests.builders import T0, build_agent_job, build_job, build_run, build_run_at

HOUR = timedelta(hours=1)
FAILURES = [RunStatus.FAILED, RunStatus.TIMEOUT, RunStatus.CRASHED]


def kinds(alerts: list[Alert]) -> list[AlertKind]:
    return [alert.kind for alert in alerts]


def history_newest_first(statuses_oldest_first: list[RunStatus]) -> list[RunRecord]:
    runs = [
        build_run_at(T0 + HOUR * index, run_id=f"old-{index}", status=status)
        for index, status in enumerate(statuses_oldest_first)
    ]
    return list(reversed(runs))


def next_run(history: list[RunRecord], status: RunStatus, **overrides: object) -> RunRecord:
    started = T0 + HOUR * (len(history) + 1)
    return build_run_at(started, run_id=f"run-{len(history)}", status=status, **overrides)


def alerts_for_sequence(statuses: list[RunStatus], repeat_every: int) -> list[Alert]:
    job = build_job(notify={"repeat_every": repeat_every})
    history: list[RunRecord] = []
    alerts: list[Alert] = []
    for status in statuses:
        run = next_run(history, status)
        alerts.extend(decide_run_alerts(run, previous=history, job=job))
        history = [run, *history]
    return alerts


def test_first_failure_alerts_with_details() -> None:
    run = build_run(
        status=RunStatus.FAILED, exit_code=3, output_tail="\n".join(f"line {n}" for n in range(40))
    )

    [alert] = decide_run_alerts(run, previous=[], job=build_job(name="Nightly"))

    assert alert.kind is AlertKind.FAILURE
    assert alert.job_id == "job-a"
    for expected in ("Nightly", "failed", "退出码 3", "run-1", "line 39", "line 10"):
        assert expected in alert.text
    assert "line 9\n" not in alert.text


def test_timeout_and_crash_also_count_as_failures() -> None:
    for status in (RunStatus.TIMEOUT, RunStatus.CRASHED):
        run = build_run(status=status)

        assert kinds(decide_run_alerts(run, previous=[], job=build_job())) == [AlertKind.FAILURE]


def test_failure_alert_is_silenced_by_on_failure_false() -> None:
    run = build_run(status=RunStatus.FAILED)

    assert decide_run_alerts(run, previous=[], job=build_job(notify={"on_failure": False})) == []


def test_second_consecutive_failure_stays_quiet() -> None:
    history = history_newest_first([RunStatus.FAILED])
    run = next_run(history, RunStatus.FAILED)

    assert decide_run_alerts(run, previous=history, job=build_job()) == []


def test_repeat_failure_alert_reports_the_streak_length() -> None:
    history = history_newest_first([RunStatus.FAILED] * 6)
    run = next_run(history, RunStatus.FAILED)

    [alert] = decide_run_alerts(run, previous=history, job=build_job())

    assert alert.kind is AlertKind.REPEAT_FAILURE
    assert "已连续失败 7 次" in alert.text


def test_skips_and_misses_do_not_break_the_failure_streak() -> None:
    history = history_newest_first(
        [RunStatus.FAILED, RunStatus.SKIPPED_OVERLAP, RunStatus.MISSED, RunStatus.FAILED]
    )
    run = next_run(history, RunStatus.FAILED, output_tail="x")

    [alert] = decide_run_alerts(run, previous=history, job=build_job(notify={"repeat_every": 2}))
    assert alert.kind is AlertKind.REPEAT_FAILURE
    assert "已连续失败 3 次" in alert.text


def test_recovery_reports_how_long_the_job_was_down() -> None:
    history = history_newest_first([RunStatus.OK, RunStatus.FAILED, RunStatus.FAILED])
    run = next_run(history, RunStatus.OK)

    [alert] = decide_run_alerts(run, previous=history, job=build_job())

    assert alert.kind is AlertKind.RECOVERY
    first_failure_start = T0 + HOUR
    assert alert.text.endswith(f"中断了 {describe_downtime(run.finished_at - first_failure_start)}")


def test_recovery_is_silenced_by_on_recovery_false() -> None:
    history = history_newest_first([RunStatus.FAILED])
    run = next_run(history, RunStatus.OK)

    assert (
        decide_run_alerts(run, previous=history, job=build_job(notify={"on_recovery": False})) == []
    )


def test_success_after_success_is_silent_by_default() -> None:
    history = history_newest_first([RunStatus.OK])

    assert (
        decide_run_alerts(next_run(history, RunStatus.OK), previous=history, job=build_job()) == []
    )


def test_success_report_shows_name_duration_and_last_lines() -> None:
    output = "\n".join(f"fetched {n}" for n in range(30))
    run = build_run(output_tail=output)

    [alert] = decide_run_alerts(
        run, previous=[], job=build_job(name="Hourly", notify={"on_success": True})
    )

    assert alert.kind is AlertKind.SUCCESS_REPORT
    expected_lines = "\n".join(f"fetched {n}" for n in range(30 - SUCCESS_REPORT_LINES, 30))
    assert alert.text == f"运行报告：Hourly\n耗时 5.0 秒\n{expected_lines}"


def test_recovery_and_success_report_are_both_sent() -> None:
    history = history_newest_first([RunStatus.FAILED])
    run = next_run(history, RunStatus.OK)

    alerts = decide_run_alerts(run, previous=history, job=build_job(notify={"on_success": True}))

    assert kinds(alerts) == [AlertKind.RECOVERY, AlertKind.SUCCESS_REPORT]


def test_overlap_alert_is_sent_the_first_time() -> None:
    run = build_run(status=RunStatus.SKIPPED_OVERLAP, exit_code=None, output_tail="")

    [alert] = decide_run_alerts(run, previous=[], job=build_job(name="Nightly"))

    assert alert.kind is AlertKind.OVERLAP
    assert alert.text == "Nightly 上一次还没跑完，本次触发已跳过（run_id=run-1）"


def test_overlap_alert_is_rate_limited_to_once_per_hour() -> None:
    first = build_run_at(T0, run_id="skip-1", status=RunStatus.SKIPPED_OVERLAP)
    soon = build_run_at(
        T0 + OVERLAP_ALERT_INTERVAL - timedelta(seconds=1),
        run_id="skip-2",
        status=RunStatus.SKIPPED_OVERLAP,
    )
    later = build_run_at(
        T0 + OVERLAP_ALERT_INTERVAL, run_id="skip-3", status=RunStatus.SKIPPED_OVERLAP
    )

    assert decide_run_alerts(soon, previous=[first], job=build_job()) == []
    assert kinds(decide_run_alerts(later, previous=[first], job=build_job())) == [AlertKind.OVERLAP]


def test_missed_runs_do_not_alert() -> None:
    run = build_run(status=RunStatus.MISSED)

    assert decide_run_alerts(run, previous=[], job=build_job()) == []


def test_idempotency_key_combines_run_id_and_kind() -> None:
    history = history_newest_first([RunStatus.FAILED])
    run = next_run(history, RunStatus.OK)

    keys = [
        a.idempotency_key
        for a in decide_run_alerts(
            run, previous=history, job=build_job(notify={"on_success": True})
        )
    ]

    assert keys == [f"job:{run.run_id}:recovery", f"job:{run.run_id}:success_report"]


@given(
    statuses=st.lists(st.sampled_from(list(RunStatus)), max_size=12),
    last=st.sampled_from([RunStatus.OK]),
)
def test_a_successful_run_never_raises_a_failure_alert(
    statuses: list[RunStatus], last: RunStatus
) -> None:
    history = history_newest_first(statuses)
    run = next_run(history, last)

    produced = kinds(
        decide_run_alerts(run, previous=history, job=build_job(notify={"on_success": True}))
    )

    assert AlertKind.FAILURE not in produced
    assert AlertKind.REPEAT_FAILURE not in produced


@given(
    failures=st.integers(min_value=1, max_value=40),
    repeat_every=st.integers(min_value=1, max_value=10),
)
def test_failure_alert_count_follows_the_repeat_schedule(failures: int, repeat_every: int) -> None:
    alerts = alerts_for_sequence([RunStatus.FAILED] * failures, repeat_every)

    assert len(alerts) == 1 + (failures - 1) // repeat_every


@given(
    statuses=st.lists(st.sampled_from(list(RunStatus)), min_size=1, max_size=15),
    repeat_every=st.integers(min_value=1, max_value=4),
)
def test_idempotency_keys_are_unique_across_a_history(
    statuses: list[RunStatus], repeat_every: int
) -> None:
    keys = [a.idempotency_key for a in alerts_for_sequence(statuses, repeat_every)]

    assert len(keys) == len(set(keys))


def test_no_stall_alert_without_expectation() -> None:
    job = build_job()

    assert (
        decide_stall_alert(
            job, last_success_at=T0, stalled_since_alerted=False, now=T0 + 100 * HOUR
        )
        is None
    )


def test_stall_alert_when_no_success_within_the_window() -> None:
    job = build_job(name="Sync", expect_success_within=timedelta(hours=3))

    alert = decide_stall_alert(
        job,
        last_success_at=T0,
        stalled_since_alerted=False,
        now=T0 + 3 * HOUR + timedelta(seconds=1),
    )

    assert alert is not None
    assert alert.kind is AlertKind.STALLED
    assert "Sync" in alert.text
    assert alert.job_id == "job-a"


def test_no_stall_alert_exactly_at_the_window_edge() -> None:
    job = build_job(expect_success_within=timedelta(hours=3))

    assert (
        decide_stall_alert(job, last_success_at=T0, stalled_since_alerted=False, now=T0 + 3 * HOUR)
        is None
    )


def test_stall_alert_is_not_repeated_once_sent() -> None:
    job = build_job(expect_success_within=timedelta(hours=3))

    assert (
        decide_stall_alert(job, last_success_at=T0, stalled_since_alerted=True, now=T0 + 9 * HOUR)
        is None
    )


def test_paused_jobs_do_not_stall() -> None:
    job = build_job(expect_success_within=timedelta(hours=3), enabled=False)

    assert (
        decide_stall_alert(job, last_success_at=T0, stalled_since_alerted=False, now=T0 + 9 * HOUR)
        is None
    )


def test_stall_alert_key_changes_with_the_baseline() -> None:
    job = build_job(expect_success_within=timedelta(hours=1))
    now = T0 + 9 * HOUR

    first = decide_stall_alert(job, last_success_at=T0, stalled_since_alerted=False, now=now)
    second = decide_stall_alert(
        job, last_success_at=T0 + HOUR, stalled_since_alerted=False, now=now
    )

    assert first is not None
    assert second is not None
    assert first.idempotency_key != second.idempotency_key


def test_digest_counts_successes_and_failures_per_job() -> None:
    jobs = [build_job(id="a", name="Alpha"), build_job(id="b", name="Beta")]
    runs = [
        build_run(run_id="1", job_id="a", status=RunStatus.OK),
        build_run(run_id="2", job_id="a", status=RunStatus.OK),
        build_run(run_id="3", job_id="a", status=RunStatus.FAILED),
        build_run(run_id="4", job_id="b", status=RunStatus.SKIPPED_OVERLAP),
    ]

    digest = build_digest(jobs, runs_24h=runs, now=T0, stalled_job_ids=frozenset({"b"}))

    assert digest.kind is AlertKind.DIGEST
    assert digest.idempotency_key == "digest:2026-12-11"
    assert digest.text == (
        "日报 2026-12-11\n- Alpha: 成功 2 次，失败 1 次\n- Beta: 成功 0 次，失败 0 次，疑似停摆"
    )


def test_digest_does_not_flag_jobs_that_are_not_stalled() -> None:
    digest = build_digest([build_job(name="Alpha")], runs_24h=[], now=T0)

    assert digest.text == "日报 2026-12-11\n- Alpha: 成功 0 次，失败 0 次"


def test_digest_marks_paused_jobs() -> None:
    digest = build_digest([build_job(name="Alpha", enabled=False)], runs_24h=[], now=T0)

    assert "Alpha: 已暂停" in digest.text


def test_digest_with_no_jobs_says_so() -> None:
    assert build_digest([], runs_24h=[], now=T0).text == "日报 2026-12-11\n没有配置任何任务"


def test_startup_notice_lists_version_last_stop_and_missed_jobs() -> None:
    missed = [build_run(run_id="m1", job_id="job-a", status=RunStatus.MISSED, scheduled_at=T0)]

    notice = build_startup_notice(
        version="0.2.0", started_at=T0 + HOUR, last_stop_at=T0, missed=missed
    )

    assert notice.kind is AlertKind.STARTUP
    assert notice.job_id is None
    assert notice.idempotency_key == f"startup:{(T0 + HOUR).isoformat()}"
    assert notice.text == (
        f"larkBot 已启动，版本 0.2.0，上次退出 {T0.isoformat()}\n"
        f"停机期间错过的任务：\n- job-a 计划于 {T0.isoformat()}"
    )


def test_startup_notice_handles_first_start_without_missed_jobs() -> None:
    notice = build_startup_notice(version="0.2.0", started_at=T0, last_stop_at=None, missed=[])

    assert notice.text == "larkBot 已启动，版本 0.2.0，首次启动"


def test_startup_notice_lists_interrupted_runs_and_counts_suppressed_restarts() -> None:
    notice = build_startup_notice(
        version="0.2.0",
        started_at=T0,
        last_stop_at=None,
        missed=[],
        interrupted=["job-a (run-1)"],
        restarts=3,
    )

    assert notice.text == (
        "larkBot 已启动，版本 0.2.0，首次启动\n"
        "退出或重启时中断的任务：\n- job-a (run-1)\n"
        "期间重启 3 次"
    )


def test_interrupted_runs_do_not_break_or_extend_a_failure_streak() -> None:
    history = history_newest_first(
        [RunStatus.FAILED, RunStatus.INTERRUPTED, RunStatus.FAILED, RunStatus.INTERRUPTED]
    )
    run = next_run(history, RunStatus.FAILED)

    [alert] = decide_run_alerts(run, previous=history, job=build_job(notify={"repeat_every": 2}))

    assert alert.kind is AlertKind.REPEAT_FAILURE
    assert "已连续失败 3 次" in alert.text


def test_an_interrupted_run_is_neither_a_failure_nor_a_success() -> None:
    run = build_run(status=RunStatus.INTERRUPTED)

    assert run.is_failure is False
    assert decide_run_alerts(run, previous=[], job=build_job(notify={"on_success": True})) == []


@given(
    statuses=st.lists(st.sampled_from([RunStatus.OK, *FAILURES]), max_size=10),
    interrupted_after=st.sets(st.integers(min_value=0, max_value=9), max_size=10),
    last=st.sampled_from([RunStatus.OK, *FAILURES]),
)
def test_interrupted_runs_never_change_the_alerts_for_a_run(
    statuses: list[RunStatus], interrupted_after: set[int], last: RunStatus
) -> None:
    job = build_job(notify={"on_success": True, "repeat_every": 2})
    plain = history_newest_first(statuses)
    interrupted = [
        build_run_at(
            T0 + HOUR * index + HOUR / 2, run_id=f"int-{index}", status=RunStatus.INTERRUPTED
        )
        for index in interrupted_after
        if index < len(statuses)
    ]
    mixed = sorted([*plain, *interrupted], key=lambda run: run.started_at, reverse=True)
    run = next_run(plain, last)

    assert decide_run_alerts(run, previous=mixed, job=job) == decide_run_alerts(
        run, previous=plain, job=job
    )


def test_an_agent_result_is_sent_as_its_own_card() -> None:
    run = build_run(status=RunStatus.OK, exit_code=None, output_tail="## 今日日程\n- 10:00 周会\n")

    [alert] = decide_run_alerts(run, previous=[], job=build_agent_job(name="简报"))

    assert alert.kind is AlertKind.AGENT_RESULT
    assert alert.text == "简报\n## 今日日程\n- 10:00 周会"
    assert alert.idempotency_key == "job:run-1:agent_result"
    assert alert.card_json is not None
    assert "10:00 周会" in alert.card_json


@pytest.mark.parametrize("output", ["NO_UPDATE", "  NO_UPDATE\n", "", "   "])
def test_an_agent_with_nothing_to_say_stays_quiet(output: str) -> None:
    run = build_run(status=RunStatus.OK, output_tail=output)

    assert decide_run_alerts(run, previous=[], job=build_agent_job()) == []


def test_an_agent_set_to_never_stays_quiet() -> None:
    run = build_run(status=RunStatus.OK, output_tail="结果")

    assert (
        decide_run_alerts(run, previous=[], job=build_agent_job(notify={"on_result": "never"}))
        == []
    )


def test_a_changed_only_agent_skips_a_repeat_of_its_last_result() -> None:
    job = build_agent_job(notify={"on_result": "changed"})
    history = [
        build_run_at(T0 + HOUR, run_id="old-2", status=RunStatus.INTERRUPTED, output_tail=""),
        build_run_at(T0, run_id="old-1", status=RunStatus.OK, output_tail="A 涨了\n"),
    ]

    same = next_run(history, RunStatus.OK, output_tail="A 涨了")
    changed = next_run(history, RunStatus.OK, output_tail="A 跌了")

    assert decide_run_alerts(same, previous=history, job=job) == []
    assert kinds(decide_run_alerts(changed, previous=history, job=job)) == [AlertKind.AGENT_RESULT]
    assert kinds(decide_run_alerts(same, previous=[], job=job)) == [AlertKind.AGENT_RESULT]


def test_a_recovered_agent_reports_recovery_and_its_result() -> None:
    history = history_newest_first([RunStatus.FAILED])
    run = next_run(history, RunStatus.OK, output_tail="恢复后的结果")

    assert kinds(decide_run_alerts(run, previous=history, job=build_agent_job())) == [
        AlertKind.RECOVERY,
        AlertKind.AGENT_RESULT,
    ]


def test_a_failed_agent_run_alerts_like_a_command() -> None:
    run = build_run(
        status=RunStatus.FAILED, exit_code=None, output_tail="jobs.agent_failed: 超出轮数"
    )

    assert kinds(decide_run_alerts(run, previous=[], job=build_agent_job())) == [AlertKind.FAILURE]


@given(st.text(max_size=50))
def test_a_never_agent_never_sends_a_result(output: str) -> None:
    run = build_run(status=RunStatus.OK, output_tail=output)
    job = build_agent_job(notify={"on_result": "never"})

    assert AlertKind.AGENT_RESULT not in kinds(decide_run_alerts(run, previous=[], job=job))


def test_a_manual_run_with_nothing_to_say_still_answers() -> None:
    run = build_run(status=RunStatus.OK, trigger=RunTrigger.MANUAL, output_tail="NO_UPDATE")

    [alert] = decide_run_alerts(run, previous=[], job=build_agent_job())

    assert alert.kind is AlertKind.AGENT_RESULT
    assert alert.card_json is not None
    assert "这次没有值得汇报的新内容" in alert.card_json


def test_a_changed_only_agent_compares_with_its_last_real_result() -> None:
    job = build_agent_job(notify={"on_result": "changed"})
    history = [
        build_run_at(T0 + HOUR, run_id="old-2", status=RunStatus.OK, output_tail="NO_UPDATE"),
        build_run_at(T0, run_id="old-1", status=RunStatus.OK, output_tail="A 涨了"),
    ]

    same = next_run(history, RunStatus.OK, output_tail="A 涨了")

    assert decide_run_alerts(same, previous=history, job=job) == []
