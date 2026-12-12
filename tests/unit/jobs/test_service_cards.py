from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from jobs.model import Alert, RunStatus
from jobs.spec import InvalidJobsFile
from shared.result import Err
from tests.builders import T0, build_job
from tests.unit.jobs.test_service import build_harness, rebuild_after_history, run_ok

TOKYO = "Asia/Tokyo"


def card_of(alert: Alert) -> dict[str, Any]:
    assert alert.card_json is not None
    card: dict[str, Any] = json.loads(alert.card_json)
    return card


def test_run_alert_cards_use_the_timezone_from_jobs_yaml() -> None:
    harness = build_harness(timezone=TOKYO)
    harness.runner.queue(RunStatus.FAILED, "boom")

    run_ok(harness)

    [alert] = harness.notifier.sent
    assert "12-11 17:00" in json.dumps(card_of(alert), ensure_ascii=False)


def test_stall_card_uses_the_timezone_from_jobs_yaml() -> None:
    harness = build_harness(build_job(expect_success_within=timedelta(hours=1)), timezone=TOKYO)
    harness.service.check_stalls(T0)

    harness.service.check_stalls(T0 + timedelta(hours=2))

    [alert] = harness.notifier.sent
    assert "12-11 17:00" in json.dumps(card_of(alert), ensure_ascii=False)


def test_startup_notice_card_uses_the_timezone_from_jobs_yaml() -> None:
    harness = build_harness(now=T0 + timedelta(hours=5), timezone=TOKYO)
    harness.state.set("heartbeat_at", T0.isoformat())
    harness = rebuild_after_history(harness)

    harness.service.startup_notice("0.3.0")

    [alert] = harness.notifier.sent
    assert "12-11 17:00" in json.dumps(card_of(alert), ensure_ascii=False)


def test_invalid_config_alert_carries_a_red_card() -> None:
    harness = build_harness()

    harness.service.report_invalid_config(
        InvalidJobsFile("jobs.invalid_spec", "jobs[0].timeout: bad", kept_previous=False)
    )
    harness.service.report_invalid_config(Err("jobs.invalid_spec", "jobs[1].name: bad"))

    lost, kept = (card_of(alert) for alert in harness.notifier.sent)
    assert lost["header"]["template"] == "red"
    assert "当前没有任何任务在运行" in json.dumps(lost, ensure_ascii=False)
    assert "jobs[0].timeout: bad" in json.dumps(lost, ensure_ascii=False)
    assert "继续使用上一份有效配置" in json.dumps(kept, ensure_ascii=False)
