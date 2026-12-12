from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from jobs.model import Alert, RunStatus
from jobs.policy import (
    build_digest,
    build_startup_notice,
    decide_run_alerts,
    decide_stall_alert,
)
from tests.builders import T0, build_job, build_run, build_run_at

HOUR = timedelta(hours=1)
UTC_ZONE = "UTC"
FAILURES = [RunStatus.FAILED, RunStatus.TIMEOUT, RunStatus.CRASHED]


def card_text(alert: Alert) -> str:
    assert alert.card_json is not None
    return alert.card_json


def card_of(alert: Alert) -> dict[str, Any]:
    card: dict[str, Any] = json.loads(card_text(alert))
    return card


def title_and_template(alert: Alert) -> tuple[str, str]:
    header = card_of(alert)["header"]
    return header["title"]["content"], header["template"]


def test_a_first_failure_carries_a_red_card_in_the_jobs_timezone() -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1)

    [alert] = decide_run_alerts(run, previous=[], job=build_job(name="Sync"), timezone=UTC_ZONE)

    assert title_and_template(alert) == ("任务失败：Sync", "red")
    assert "12-11 08:00" in card_text(alert)


def test_the_default_timezone_is_the_jobs_file_default() -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1)

    [alert] = decide_run_alerts(run, previous=[], job=build_job())

    assert "12-11 16:00" in card_text(alert)


def test_a_repeated_failure_card_shows_the_streak() -> None:
    previous = [build_run_at(T0 - HOUR, run_id="old", status=RunStatus.FAILED)]
    run = build_run(status=RunStatus.FAILED, exit_code=1)

    [alert] = decide_run_alerts(run, previous=previous, job=build_job(notify={"repeat_every": 1}))

    assert card_of(alert)["header"]["subtitle"]["content"] == "已连续失败 2 次"


def test_recovery_success_and_overlap_alerts_carry_their_cards() -> None:
    previous = [build_run_at(T0 - HOUR, run_id="old", status=RunStatus.FAILED)]
    job = build_job(name="Sync", notify={"on_success": True})

    recovery, success = decide_run_alerts(build_run(), previous=previous, job=job)
    [overlap] = decide_run_alerts(build_run(status=RunStatus.SKIPPED_OVERLAP), previous=[], job=job)

    assert title_and_template(recovery) == ("已恢复：Sync", "green")
    assert title_and_template(success) == ("运行报告：Sync", "green")
    assert title_and_template(overlap) == ("已跳过：Sync", "orange")


def test_a_stall_alert_carries_an_orange_card() -> None:
    job = build_job(name="Sync", expect_success_within=timedelta(hours=1))

    alert = decide_stall_alert(
        job,
        last_success_at=T0,
        stalled_since_alerted=False,
        now=T0 + 2 * HOUR,
        timezone=UTC_ZONE,
    )

    assert alert is not None
    assert title_and_template(alert) == ("疑似停摆：Sync", "orange")
    assert "12-11 08:00" in card_text(alert)


def test_digest_and_startup_notice_carry_cards() -> None:
    digest = build_digest([build_job()], runs_24h=[], now=T0)
    startup = build_startup_notice(
        version="1.0.0",
        started_at=T0,
        last_stop_at=T0 - HOUR,
        missed=[],
        timezone=UTC_ZONE,
    )

    assert title_and_template(digest) == ("日报 2026-12-11", "green")
    assert title_and_template(startup) == ("larkBot 已启动", "turquoise")
    assert "12-11 07:00" in card_text(startup)


@given(
    statuses=st.lists(st.sampled_from([RunStatus.OK, *FAILURES]), max_size=8),
    last=st.sampled_from([RunStatus.OK, RunStatus.SKIPPED_OVERLAP, *FAILURES]),
)
def test_every_run_alert_carries_a_card(statuses: list[RunStatus], last: RunStatus) -> None:
    previous = [
        build_run_at(T0 - HOUR * (index + 1), run_id=f"old-{index}", status=status)
        for index, status in enumerate(statuses)
    ]
    run = build_run_at(T0, run_id="now", status=last)
    job = build_job(notify={"on_success": True, "repeat_every": 1})

    for alert in decide_run_alerts(run, previous=previous, job=job):
        assert card_of(alert)["schema"] == "2.0"
