from __future__ import annotations

from datetime import timedelta

import pytest

from jobs.change import AppliedChange, ChangeKind, EditKind, JobChange, JobEdit
from jobs.model import RunStatus, RunTrigger
from shared.result import Err, Ok
from tests.builders import T0, build_job
from tests.unit.jobs.test_interactive_cards import buttons_of, header_of, markdown_of
from tests.unit.jobs.test_service import build_harness, run_ok


def applied(result: object) -> AppliedChange:
    assert isinstance(result, Ok)
    assert isinstance(result.value, AppliedChange)
    return result.value


def test_delete_removes_the_job_and_returns_its_yaml() -> None:
    harness = build_harness(build_job(id="a", name="Alpha"), build_job(id="b"))

    result = applied(harness.service.apply_change(JobChange(ChangeKind.DELETE, "a")))

    assert result.summary == "已删除 Alpha"
    assert result.job_name == "Alpha"
    assert result.removed_yaml == "  - id: a\n"
    assert [job.id for job in harness.source.current().jobs] == ["b"]


def test_delete_keeps_the_run_history() -> None:
    harness = build_harness()
    run_ok(harness)

    harness.service.apply_change(JobChange(ChangeKind.DELETE, "job-a"))

    assert [run.job_id for run in harness.history.recent("job-a", limit=5)] == ["job-a"]


def test_delete_forgets_the_stall_and_baseline_of_the_job() -> None:
    harness = build_harness(build_job(expect_success_within=timedelta(hours=1)))
    harness.service.check_stalls(harness.clock.now())
    harness.clock.advance(timedelta(hours=2))
    harness.service.check_stalls(harness.clock.now())
    assert harness.state.get("stall_alerted") == '["job-a"]'

    harness.service.apply_change(JobChange(ChangeKind.DELETE, "job-a"))

    assert harness.state.get("stall_alerted") == "[]"
    assert harness.state.get("enabled_since") == "{}"


def test_pause_resume_and_run_go_through_the_same_door() -> None:
    harness = build_harness()

    paused = applied(harness.service.apply_change(JobChange(ChangeKind.PAUSE, "job-a")))
    assert paused.summary == "已暂停 Job A"
    assert paused.removed_yaml is None
    assert harness.source.current().jobs[0].enabled is False

    resumed = applied(harness.service.apply_change(JobChange(ChangeKind.RESUME, "job-a")))
    assert resumed.summary == "已恢复 Job A"
    assert harness.source.current().jobs[0].enabled is True

    started = applied(harness.service.apply_change(JobChange(ChangeKind.RUN, "job-a")))
    assert started.summary == "已开始 Job A，run_id=run-1"
    harness.run_deferred()
    assert harness.runner.calls == [("job-a", "run-1", RunTrigger.MANUAL)]


@pytest.mark.parametrize("kind", list(ChangeKind))
def test_an_unknown_job_is_refused_without_mentioning_commands(kind: ChangeKind) -> None:
    harness = build_harness()

    result = harness.service.apply_change(JobChange(kind, "ghost"))

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"
    assert "ghost" in result.message
    assert "/" not in result.message


def test_a_failed_removal_is_passed_on() -> None:
    harness = build_harness()
    harness.source.fail_removal = Err("jobs.invalid_yaml", "坏了")

    result = harness.service.apply_change(JobChange(ChangeKind.DELETE, "job-a"))

    assert result == Err("jobs.invalid_yaml", "坏了")


def test_running_a_job_that_is_already_running_is_refused() -> None:
    harness = build_harness()
    results: list[object] = []
    harness.runner.during_run = lambda: results.append(
        harness.service.apply_change(JobChange(ChangeKind.RUN, "job-a"))
    )

    run_ok(harness)

    [result] = results
    assert isinstance(result, Err)
    assert result.code == "jobs.already_running"


def test_job_looks_up_one_job() -> None:
    harness = build_harness()

    found = harness.service.job("job-a")
    missing = harness.service.job("ghost")

    assert isinstance(found, Ok)
    assert found.value.name == "Job A"
    assert isinstance(missing, Err)
    assert missing.code == "jobs.unknown_job"


def test_list_card_shows_running_jobs_and_last_runs() -> None:
    harness = build_harness(build_job(id="a"), build_job(id="b"), timezone="Asia/Shanghai")
    run_ok(harness, "a")
    cards: list[dict[str, object]] = []
    harness.runner.during_run = lambda: cards.append(harness.service.list_card(notice="note"))

    run_ok(harness, "b")

    [card] = cards
    text = markdown_of(card)
    assert text.startswith("note")
    assert "上次 成功 12-11 16:00" in text
    assert "<font color='blue'>运行中</font>" in text
    labels = [label for label, _, _ in buttons_of(card)]
    assert labels == ["暂停", "立即运行", "删除", "暂停", "删除"]


def test_job_card_shows_the_recent_runs_of_one_job() -> None:
    harness = build_harness(timezone="Asia/Shanghai")
    run_ok(harness)

    card = harness.service.job_card("job-a")
    missing = harness.service.job_card("ghost")

    assert isinstance(card, Ok)
    assert header_of(card.value) == ("Job A", "blue", "启用")
    assert "12-11 16:00 成功" in markdown_of(card.value)
    assert isinstance(missing, Err)


def test_recent_runs_cover_the_last_day() -> None:
    harness = build_harness(timezone="Asia/Shanghai")
    run_ok(harness)
    harness.clock.advance(timedelta(hours=25))
    harness.runner.queue(RunStatus.FAILED)
    run_ok(harness)

    card = harness.service.recent_runs_card()
    text = harness.service.recent_runs_text()

    assert header_of(card) == ("最近 1 天的运行", "red", "共 1 次，失败 1 次")
    assert "12-12 17:00" in markdown_of(card)
    assert text == "最近 1 天运行 1 次，失败 1 次\n- 12-12 17:00 job-a 失败"


def test_recent_runs_text_without_runs() -> None:
    harness = build_harness(now=T0)

    assert harness.service.recent_runs_text() == "最近 1 天没有运行记录"


BRIEF = 'id: brief\nname: 早报\ntype: agent\nschedule: "0 8 * * *"\nprompt: x\n'


def test_a_preview_pairs_the_new_job_with_the_one_it_replaces() -> None:
    harness = build_harness(build_job(id="a", name="Alpha"))

    added = harness.service.preview_edit(EditKind.ADD, BRIEF, job_id="")
    modified = harness.service.preview_edit(
        EditKind.MODIFY, BRIEF.replace("brief", "a"), job_id="a"
    )

    assert isinstance(added, Ok)
    assert (added.value.edit, added.value.job.name, added.value.previous) == (
        JobEdit(EditKind.ADD, "brief", BRIEF.replace('"0 8 * * *"', "0 8 * * *")),
        "早报",
        None,
    )
    assert isinstance(modified, Ok)
    assert modified.value.previous is not None
    assert modified.value.previous.name == "Alpha"
    assert harness.source.current().jobs[0].name == "Alpha"


def test_applying_an_edit_writes_it_and_reports_the_old_config() -> None:
    harness = build_harness(build_job(id="a", name="Alpha"))

    added = applied(harness.service.apply_edit(JobEdit(EditKind.ADD, "brief", BRIEF)))
    modified = applied(
        harness.service.apply_edit(JobEdit(EditKind.MODIFY, "a", BRIEF.replace("brief", "a")))
    )

    assert (added.summary, added.previous_yaml) == ("已新增 早报", None)
    assert (modified.summary, modified.previous_yaml) == ("已修改 早报", "  - id: a\n")
    assert [job.id for job in harness.source.current().jobs] == ["a", "brief"]


def test_an_edit_is_checked_again_when_it_is_applied() -> None:
    harness = build_harness(build_job(id="a"))
    pending_add = JobEdit(EditKind.ADD, "brief", BRIEF)
    pending_modify = JobEdit(EditKind.MODIFY, "a", BRIEF.replace("brief", "a"))
    harness.source.replace_jobs(build_job(id="brief"))

    late_add = harness.service.apply_edit(pending_add)
    late_modify = harness.service.apply_edit(pending_modify)

    assert isinstance(late_add, Err)
    assert late_add.code == "jobs.job_exists"
    assert isinstance(late_modify, Err)
    assert late_modify.code == "jobs.unknown_job"
    assert [job.id for job in harness.source.current().jobs] == ["brief"]
