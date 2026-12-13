from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from jobs.change import AppliedChange, ChangeKind, JobChange
from jobs.interactive_cards import (
    MAX_JOBS_IN_LIST,
    MAX_RUNS_IN_CARD,
    change_confirm_card,
    change_failed_card,
    change_result_card,
    closed_card,
    describe_command,
    describe_schedule,
    job_detail_card,
    job_list_card,
    recent_runs_card,
)
from jobs.model import RunStatus
from jobs.schedule import CronSchedule, IntervalSchedule
from jobs.spec import JobsFile
from tests.builders import T0, build_agent_job, build_job, build_run, build_run_at, build_shell_job

SHANGHAI = "Asia/Shanghai"
LATER = T0 + timedelta(hours=1)
type Card = dict[str, Any]


def walk(node: object) -> list[Card]:
    if isinstance(node, dict):
        return [node, *(found for value in node.values() for found in walk(value))]
    if isinstance(node, list):
        return [found for item in node for found in walk(item)]
    return []


def markdown_of(card: Card) -> str:
    return "\n".join(
        node["content"] for node in walk(card["body"]) if node.get("tag") == "markdown"
    )


def buttons_of(card: Card) -> list[tuple[str, dict[str, str], str]]:
    return [
        (node["text"]["content"], node["behaviors"][0]["value"], node["type"])
        for node in walk(card["body"])
        if node.get("tag") == "button"
    ]


def header_of(card: Card) -> tuple[str, str, str | None]:
    header = card["header"]
    subtitle = header.get("subtitle", {}).get("content")
    return header["title"]["content"], header["template"], subtitle


def list_card(*jobs: Any, **overrides: Any) -> Card:
    options: dict[str, Any] = {"last_runs": {}, "running_job_ids": frozenset(), "now": T0}
    options.update(overrides)
    return job_list_card(JobsFile(timezone=SHANGHAI, jobs=tuple(jobs)), **options)


def test_the_list_shows_every_job_with_its_state_and_schedule() -> None:
    card = list_card(
        build_job(id="a", name="Alpha"),
        build_job(
            id="b", name="Beta", enabled=False, schedule=IntervalSchedule(timedelta(minutes=15))
        ),
    )

    text = markdown_of(card)
    assert header_of(card) == ("定时任务", "blue", "共 2 个")
    assert "**Alpha** `a`" in text
    assert "<font color='green'>启用</font>" in text
    assert "cron `0 * * * *` · 下次 12-11 17:00" in text
    assert "<font color='grey'>已暂停</font>" in text
    assert "每 15 分钟 · 下次 - · 上次 -" in text


def test_each_job_gets_pause_or_resume_run_and_delete_buttons() -> None:
    card = list_card(build_job(id="a"), build_job(id="b", enabled=False))

    assert buttons_of(card) == [
        ("暂停", {"op": "pause", "job_id": "a", "view": "list"}, "default"),
        ("立即运行", {"op": "run", "job_id": "a", "view": "list"}, "default"),
        ("删除", {"op": "delete", "job_id": "a", "view": "list"}, "danger"),
        ("恢复", {"op": "resume", "job_id": "b", "view": "list"}, "default"),
        ("立即运行", {"op": "run", "job_id": "b", "view": "list"}, "default"),
        ("删除", {"op": "delete", "job_id": "b", "view": "list"}, "danger"),
    ]


def test_a_running_job_shows_as_running_without_a_run_button() -> None:
    card = list_card(build_job(id="a"), running_job_ids=frozenset({"a"}))

    assert "<font color='blue'>运行中</font>" in markdown_of(card)
    assert [label for label, _, _ in buttons_of(card)] == ["暂停", "删除"]


def test_the_last_run_is_shown_in_local_time_and_failures_in_red() -> None:
    run = build_run(status=RunStatus.FAILED, exit_code=1)

    text = markdown_of(list_card(build_job(), last_runs={"job-a": run}))

    assert "上次 <font color='red'>失败</font> 12-11 16:00" in text


def test_a_notice_goes_first() -> None:
    card = list_card(build_job(), notice="已暂停 Job A")

    assert card["body"]["elements"][0] == {"tag": "markdown", "content": "已暂停 Job A"}
    assert card["body"]["elements"][1] == {"tag": "hr"}


def test_an_empty_list_says_where_jobs_come_from() -> None:
    card = list_card()

    assert "data/jobs.yaml" in markdown_of(card)
    assert buttons_of(card) == []


def test_a_long_list_is_cut_and_says_how_many_are_hidden() -> None:
    jobs = [build_job(id=f"job-{index}") for index in range(MAX_JOBS_IN_LIST + 3)]

    card = list_card(*jobs)

    assert len(buttons_of(card)) == MAX_JOBS_IN_LIST * 3
    assert "还有 3 个任务没有列出" in markdown_of(card)
    assert header_of(card)[2] == f"共 {MAX_JOBS_IN_LIST + 3} 个"


def test_job_names_are_escaped() -> None:
    text = markdown_of(list_card(build_job(name="a*b_c")))

    assert "a*b_c" not in text
    assert "a&#42;b&#95;c" in text


@given(st.lists(st.from_regex(r"[a-z0-9-]{1,12}", fullmatch=True), unique=True, max_size=25))
def test_every_listed_job_appears_once_and_the_card_is_json(job_ids: list[str]) -> None:
    card = list_card(*(build_job(id=job_id) for job_id in job_ids))

    shown = [value["job_id"] for _, value, _ in buttons_of(card) if value["op"] == "delete"]
    assert shown == job_ids[:MAX_JOBS_IN_LIST]
    assert json.loads(json.dumps(card, ensure_ascii=False)) == card


def test_detail_shows_facts_recent_runs_and_the_latest_output() -> None:
    job = build_shell_job("echo hi && exit 1", name="Nightly")
    runs = [
        build_run_at(
            T0 + timedelta(hours=1), run_id="r2", status=RunStatus.FAILED, output_tail="boom"
        ),
        build_run_at(T0, run_id="r1", status=RunStatus.OK, output_tail="fine"),
    ]

    card = job_detail_card(job, runs=runs, timezone=SHANGHAI, running=False)

    text = markdown_of(card)
    assert header_of(card) == ("Nightly", "blue", "启用")
    assert "echo hi && exit 1" in text
    assert "**超时** 30 分钟" in text
    assert "12-11 17:00 <font color='red'>失败</font> 5.0 秒\n12-11 16:00 成功 5.0 秒" in text
    assert "boom" in text
    assert "fine" not in text
    assert [label for label, _, _ in buttons_of(card)] == ["暂停", "立即运行", "删除"]
    assert {value["view"] for _, value, _ in buttons_of(card)} == {"detail"}


def test_detail_can_lead_with_a_notice() -> None:
    card = job_detail_card(build_job(), runs=[], timezone=SHANGHAI, running=False, notice="好了")

    assert card["body"]["elements"][0] == {"tag": "markdown", "content": "好了"}


def test_detail_of_a_paused_job_without_runs() -> None:
    card = job_detail_card(build_job(enabled=False), runs=[], timezone=SHANGHAI, running=False)

    assert header_of(card) == ("Job A", "grey", "已暂停")
    assert "还没有运行记录" in markdown_of(card)
    assert "输出末尾" not in markdown_of(card)


def test_detail_of_a_running_job() -> None:
    card = job_detail_card(build_job(), runs=[], timezone=SHANGHAI, running=True)

    assert header_of(card)[2] == "运行中"
    assert [label for label, _, _ in buttons_of(card)] == ["暂停", "删除"]


def test_recent_runs_are_newest_first_with_job_names() -> None:
    jobs = [build_job(id="a", name="Alpha")]
    runs = [
        build_run_at(T0, run_id="r1", status=RunStatus.OK, job_id="a"),
        build_run_at(T0 + timedelta(hours=1), run_id="r2", status=RunStatus.TIMEOUT, job_id="gone"),
    ]

    card = recent_runs_card(jobs, runs=runs, timezone=SHANGHAI, window=timedelta(hours=24))

    assert header_of(card) == ("最近 1 天的运行", "red", "共 2 次，失败 1 次")
    assert markdown_of(card) == (
        "12-11 17:00 **gone** <font color='red'>超时</font> 5.0 秒\n"
        "12-11 16:00 **Alpha** 成功 5.0 秒"
    )


def test_recent_runs_without_failures_are_green_and_capped() -> None:
    runs = [
        build_run_at(T0 + timedelta(minutes=index), run_id=f"r{index}", status=RunStatus.OK)
        for index in range(MAX_RUNS_IN_CARD + 5)
    ]

    card = recent_runs_card([build_job()], runs=runs, timezone=SHANGHAI, window=timedelta(hours=6))

    assert header_of(card) == (
        "最近 6 小时的运行",
        "green",
        f"共 {MAX_RUNS_IN_CARD + 5} 次，失败 0 次",
    )
    assert len(markdown_of(card).splitlines()) == MAX_RUNS_IN_CARD


def test_no_recent_runs() -> None:
    card = recent_runs_card([], runs=[], timezone=SHANGHAI, window=timedelta(hours=24))

    assert markdown_of(card) == "还没有运行记录"


def test_a_delete_confirmation_shows_the_job_and_warns() -> None:
    job = build_job(name="Nightly")

    card = change_confirm_card(JobChange(ChangeKind.DELETE, "job-a"), job=job, proposal_id="p-1")

    text = markdown_of(card)
    assert header_of(card) == ("确认删除：Nightly？", "red", None)
    assert "echo hi" in text
    assert "运行记录会保留" in text
    assert "回复「确认」" in text
    assert buttons_of(card) == [
        ("确认删除", {"op": "confirm", "proposal_id": "p-1"}, "danger"),
        ("取消", {"op": "cancel", "proposal_id": "p-1"}, "default"),
    ]


def test_other_confirmations_are_orange_without_the_delete_warning() -> None:
    card = change_confirm_card(JobChange(ChangeKind.RUN, "job-a"), job=build_job(), proposal_id="p")

    assert header_of(card) == ("确认立即运行：Job A？", "orange", None)
    assert "运行记录会保留" not in markdown_of(card)
    assert buttons_of(card)[0] == ("确认立即运行", {"op": "confirm", "proposal_id": "p"}, "primary")


def test_a_delete_result_carries_the_removed_yaml() -> None:
    applied = AppliedChange(
        change=JobChange(ChangeKind.DELETE, "job-a"),
        job_name="Nightly",
        summary="已删除 Nightly",
        removed_yaml="  - id: job-a\n",
    )

    card = change_result_card(applied)

    assert header_of(card) == ("已删除：Nightly", "green", None)
    assert "```\n  - id: job-a\n\n```" in markdown_of(card)
    assert buttons_of(card) == []


def test_other_results_have_no_yaml() -> None:
    applied = AppliedChange(
        change=JobChange(ChangeKind.PAUSE, "job-a"), job_name="Job A", summary="已暂停 Job A"
    )

    card = change_result_card(applied)

    assert header_of(card) == ("已暂停：Job A", "green", None)
    assert markdown_of(card) == "已暂停 Job A"


def test_failures_and_closed_cards() -> None:
    failed = change_failed_card(JobChange(ChangeKind.RUN, "job-a"), message="job-a 正在运行")
    closed = closed_card(title="已取消", reason="没有改动")

    assert header_of(failed) == ("立即运行失败：job-a", "red", None)
    assert markdown_of(failed) == "job-a 正在运行"
    assert header_of(closed) == ("已取消", "grey", None)
    assert buttons_of(closed) == []


def test_schedules_and_commands_read_naturally() -> None:
    assert describe_schedule(CronSchedule("*/5 * * * *")) == "cron `*/5 * * * *`"
    assert describe_schedule(IntervalSchedule(timedelta(hours=2))) == "每 2 小时"
    assert describe_schedule(IntervalSchedule(timedelta(days=1))) == "每 1 天"
    assert describe_schedule(IntervalSchedule(timedelta(seconds=90))) == "每 90 秒"
    assert describe_command(build_job(command=("echo", "a b"))) == "echo 'a b'"
    assert describe_command(build_shell_job("ls | wc")) == "ls | wc"


def test_detail_of_an_agent_job_shows_what_it_does_and_may_write() -> None:
    job = build_agent_job(
        persona="analyst",
        allow_write=("create_doc", "append_sheet_rows"),
        write_targets=("shtA",),
        notify={"on_result": "changed"},
    )

    text = markdown_of(job_detail_card(job, runs=[], timezone=SHANGHAI, running=False))

    assert "**类型** agent · **角色** `analyst` · **最多** 15 轮" in text
    assert "**允许写入** 新建文档、表格追加行 · **联网** 否 · **结果通知** 结果变了才发" in text
    assert "**追加到** `shtA`" in text
    assert "汇总今天的日程" in text
    assert "**命令**" not in text


def test_a_read_only_agent_job_says_so() -> None:
    text = markdown_of(
        job_detail_card(build_agent_job(), runs=[], timezone=SHANGHAI, running=False)
    )

    assert "**允许写入** 无（只读） · **联网** 否 · **结果通知** 每次" in text
    assert "**追加到**" not in text


def test_a_command_job_shows_where_it_runs_and_which_env_names_it_sets() -> None:
    job = build_job(cwd="~/notes", env_file="~/notes/.env", env={"GIT_SSH_COMMAND": "secret"})

    text = markdown_of(job_detail_card(job, runs=[], timezone="UTC", running=False))

    assert (
        "**工作目录** `~/notes`\n**环境文件** `~/notes/.env`\n**环境变量** `GIT_SSH_COMMAND`"
        in text
    )
    assert "secret" not in text
