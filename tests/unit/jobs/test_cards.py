from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.cards import (
    config_invalid_card,
    describe_downtime,
    digest_card,
    failure_card,
    overlap_card,
    recovery_card,
    stall_card,
    startup_card,
    success_card,
)
from jobs.model import RunStatus
from tests.builders import T0, build_job, build_run, build_run_at

SHANGHAI = "Asia/Shanghai"
FENCE = "```"


def markdown_of(card: dict[str, Any]) -> str:
    return "\n".join(
        element["content"] for element in card["body"]["elements"] if element["tag"] == "markdown"
    )


def header_of(card: dict[str, Any]) -> tuple[str, str]:
    return card["header"]["title"]["content"], card["header"]["template"]


def test_every_card_is_a_json_2_card_with_a_title() -> None:
    job = build_job(name="Nightly sync")
    run = build_run(status=RunStatus.FAILED, exit_code=1)
    cards = [
        failure_card(job=job, run=run, streak=1, timezone=SHANGHAI),
        success_card(job=job, run=run, timezone=SHANGHAI),
        recovery_card(job=job, run=run, downtime=timedelta(hours=2), timezone=SHANGHAI),
        overlap_card(job=job, run=run, timezone=SHANGHAI),
        stall_card(job=job, last_success_at=T0, timezone=SHANGHAI),
        digest_card([job], runs_24h=[run], now=T0, stalled_job_ids=frozenset()),
        startup_card(
            version="1.0.0",
            last_stop_at=T0,
            missed=[],
            interrupted=[],
            restarts=0,
            timezone=SHANGHAI,
        ),
        config_invalid_card(message="jobs[0].timeout 无效", kept_previous=True),
    ]

    for card in cards:
        assert card["schema"] == "2.0"
        assert header_of(card)[0]
        assert json.loads(json.dumps(card, ensure_ascii=False)) == card


def test_failure_card_is_red_and_shows_status_exit_code_local_time_and_output() -> None:
    run = build_run(status=RunStatus.TIMEOUT, exit_code=None, output_tail="line 1\nline 2")

    card = failure_card(job=build_job(name="Nightly sync"), run=run, streak=1, timezone=SHANGHAI)

    assert header_of(card) == ("任务失败：Nightly sync", "red")
    text = markdown_of(card)
    assert "超时" in text
    assert "16:00" in text
    assert "run-1" in text
    assert "line 1\nline 2" in text


def test_failure_card_mentions_the_streak_only_when_repeated() -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1)

    first = failure_card(job=build_job(), run=run, streak=1, timezone=SHANGHAI)
    third = failure_card(job=build_job(), run=run, streak=3, timezone=SHANGHAI)

    assert "连续失败" not in json.dumps(first, ensure_ascii=False)
    assert "已连续失败 3 次" in json.dumps(third, ensure_ascii=False)


def test_success_and_recovery_cards_are_green() -> None:
    run = build_run(output_tail="synced 12 rows")

    success = success_card(job=build_job(name="Sync"), run=run, timezone=SHANGHAI)
    recovery = recovery_card(
        job=build_job(name="Sync"), run=run, downtime=timedelta(hours=2), timezone=SHANGHAI
    )

    assert header_of(success) == ("运行报告：Sync", "green")
    assert "synced 12 rows" in markdown_of(success)
    assert header_of(recovery) == ("已恢复：Sync", "green")
    assert "**中断时长** 2 小时" in markdown_of(recovery)


def test_overlap_and_stall_cards_are_orange() -> None:
    overlap = overlap_card(job=build_job(name="Sync"), run=build_run(), timezone=SHANGHAI)
    stall = stall_card(
        job=build_job(name="Sync", expect_success_within=timedelta(hours=6)),
        last_success_at=T0,
        timezone=SHANGHAI,
    )

    assert header_of(overlap) == ("已跳过：Sync", "orange")
    assert header_of(stall) == ("疑似停摆：Sync", "orange")
    assert "6:00:00" in markdown_of(stall)
    assert "12-11 16:00" in markdown_of(stall)


def test_digest_card_counts_runs_per_job_and_turns_orange_on_trouble() -> None:
    healthy = build_job(id="job-a", name="A")
    broken = build_job(id="job-b", name="B")
    paused = build_job(id="job-c", name="C", enabled=False)
    runs = [
        build_run_at(T0, run_id="r1", status=RunStatus.OK),
        build_run_at(T0, run_id="r2", status=RunStatus.OK),
        build_run_at(T0, run_id="r3", status=RunStatus.FAILED, job_id="job-b"),
    ]

    clean = digest_card([healthy, paused], runs_24h=runs[:2], now=T0, stalled_job_ids=frozenset())
    trouble = digest_card(
        [healthy, broken, paused], runs_24h=runs, now=T0, stalled_job_ids=frozenset({"job-a"})
    )

    assert header_of(clean) == ("日报 2026-12-11", "green")
    assert header_of(trouble)[1] == "orange"
    text = markdown_of(trouble)
    assert "成功 2 次" in text
    assert "失败 1 次" in text
    assert "已暂停" in text
    assert "疑似停摆" in text


def test_digest_card_without_jobs_says_so() -> None:
    card = digest_card([], runs_24h=[], now=T0, stalled_job_ids=frozenset())

    assert "没有配置任何任务" in markdown_of(card)


def test_startup_card_lists_missed_and_interrupted_runs_and_turns_orange() -> None:
    missed = [build_run_at(T0, run_id="m1", status=RunStatus.MISSED)]

    quiet = startup_card(
        version="1.2.0", last_stop_at=None, missed=[], interrupted=[], restarts=0, timezone=SHANGHAI
    )
    noisy = startup_card(
        version="1.2.0",
        last_stop_at=T0,
        missed=missed,
        interrupted=["job-b (run-9)"],
        restarts=2,
        timezone=SHANGHAI,
    )

    assert header_of(quiet) == ("larkBot 已启动", "turquoise")
    assert "首次启动" in markdown_of(quiet)
    assert header_of(noisy)[1] == "orange"
    text = markdown_of(noisy)
    assert "job-a" in text
    assert "job-b (run-9)" in text
    assert "重启 2 次" in text


def test_config_invalid_card_says_whether_the_previous_config_is_kept() -> None:
    kept = config_invalid_card(message="boom", kept_previous=True)
    lost = config_invalid_card(message="boom", kept_previous=False)

    assert header_of(kept) == ("jobs.yaml 校验失败", "red")
    assert "继续使用上一份有效配置" in markdown_of(kept)
    assert "当前没有任何任务在运行" in markdown_of(lost)


def test_markdown_in_a_job_name_is_shown_literally() -> None:
    job = build_job(name="**loud** <at id=all></at> [x](y)")

    card = stall_card(job=job, last_success_at=T0, timezone=SHANGHAI)

    text = markdown_of(card)
    assert "**loud**" not in text
    assert "<at" not in text
    assert "](y)" not in text


@given(st.text())
def test_output_never_escapes_its_code_block(output: str) -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1, output_tail=output[:2000])

    card = failure_card(job=build_job(), run=run, streak=1, timezone=SHANGHAI)

    assert markdown_of(card).count(FENCE) == 2


@given(st.text(min_size=1, max_size=20000))
def test_card_output_is_capped(output: str) -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1, output_tail=output[-20000:])

    card = failure_card(job=build_job(), run=run, streak=1, timezone=SHANGHAI)

    assert len(json.dumps(card, ensure_ascii=False).encode()) < 25 * 1024


def test_a_trailing_backslash_in_a_name_cannot_unbalance_the_bold_markers() -> None:
    card = stall_card(job=build_job(name="dir\\"), last_success_at=T0, timezone=SHANGHAI)

    assert "\\**" not in markdown_of(card)


def test_a_huge_config_error_is_capped() -> None:
    card = config_invalid_card(message="x" * 100_000, kept_previous=True)

    assert len(json.dumps(card, ensure_ascii=False)) < 10_000


@pytest.mark.parametrize(
    ("downtime", "expected"),
    [
        (timedelta(seconds=59, microseconds=900), "不到 1 分钟"),
        (timedelta(minutes=1), "1 分钟"),
        (timedelta(hours=1, minutes=2, seconds=6, microseconds=549399), "1 小时 2 分钟"),
        (timedelta(hours=2), "2 小时"),
        (timedelta(days=1, minutes=5), "1 天 5 分钟"),
        (timedelta(days=3, hours=4, minutes=59, seconds=59), "3 天 4 小时 59 分钟"),
    ],
)
def test_downtime_reads_in_days_hours_and_minutes(downtime: timedelta, expected: str) -> None:
    assert describe_downtime(downtime) == expected
