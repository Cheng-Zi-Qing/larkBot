from __future__ import annotations

from pathlib import Path

from jobs.change import EditKind
from jobs.diagnosis import discuss_value
from jobs.model import RunStatus, RunTrigger
from tests.unit.bot.test_job_control import CHAT, CODE, OWNER, Rig, click, rig  # noqa: F401
from tests.unit.bot.test_script_proposals import SCRIPT, script_job, script_path
from tests.unit.jobs.test_interactive_cards import header_of, markdown_of
from tests.unit.jobs.test_service import HOUR


def fail_once(rig: Rig, job_id: str) -> str:  # noqa: F811
    rig.harness.clock.advance(HOUR)
    rig.harness.runner.queue(RunStatus.FAILED)
    rig.harness.service.run_job(
        job_id, trigger=RunTrigger.SCHEDULE, scheduled_at=rig.harness.clock.now()
    )
    rig.harness.runner.calls.clear()
    return rig.harness.history.runs[-1].run_id


def add_script_job(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)
    rig.control.answer(CHAT, f"确认 {CODE}")
    rig.control.propose_edit(CHAT, EditKind.ADD, script_job(script_path(tmp_path)), job_id="")
    rig.control.answer(CHAT, f"确认 {CODE}")
    rig.harness.run_deferred()
    rig.harness.runner.calls.clear()


def test_discuss_starts_a_conversation_with_the_failure(rig: Rig) -> None:  # noqa: F811
    run_id = fail_once(rig, "a")
    rig.diagnoses[run_id] = "原因：缺文件"

    rig.control.handle_action(click(discuss_value("a", run_id)))

    [(chat_id, message)] = rig.discussions
    assert chat_id == CHAT
    assert message.startswith("我们来讨论怎么修定时任务「Alpha」（a）的这次失败：")
    assert f"run_id 填 {run_id}" in message
    assert "原因：缺文件" not in message
    assert header_of(rig.last_sent())[0] == "开始讨论修复：Alpha"


def test_the_run_detail_brings_output_and_diagnosis_as_tool_text(rig: Rig) -> None:  # noqa: F811
    run_id = fail_once(rig, "a")
    rig.diagnoses[run_id] = "原因：缺文件"
    sent_before = len(rig.channel.sent)

    detail = rig.control.run_detail("a", run_id)
    missing = rig.control.run_detail("a", "run-404")

    assert detail.startswith("定时任务「Alpha」（a）的一次运行：")
    assert "```\n原因：缺文件\n```" in detail
    assert "run-404" in missing
    assert len(rig.channel.sent) == sent_before


def test_discuss_needs_the_owner_and_a_known_run(rig: Rig) -> None:  # noqa: F811
    run_id = fail_once(rig, "a")

    rig.control.handle_action(click(discuss_value("a", run_id), operator_id="ou_other"))
    rig.control.handle_action(click(discuss_value("a", "run-404"), event_id="ev-2"))

    assert rig.discussions == []
    assert header_of(rig.last_sent())[0] == "没法开始讨论"
    assert "run-404" in markdown_of(rig.last_sent())


def test_fixing_the_script_of_a_failing_job_reruns_it(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    add_script_job(rig, tmp_path)
    fail_once(rig, "x-stats")

    rig.control.propose_script(
        CHAT, "x-stats", "run.sh", content=SCRIPT.replace("sync.mjs", "sync.mjs --retry")
    )
    assert "确认后会立即重跑一次" in markdown_of(rig.last_sent())
    rig.control.answer(CHAT, f"确认 {CODE}")

    assert header_of(rig.last_sent())[0] == "修改后重跑"
    rig.harness.run_deferred()
    assert [call[0] for call in rig.harness.runner.calls] == ["x-stats"]


def test_changing_a_healthy_script_does_not_run_it(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    add_script_job(rig, tmp_path)

    rig.control.propose_script(
        CHAT, "x-stats", "run.sh", content=SCRIPT.replace("sync.mjs", "sync.mjs --retry")
    )
    assert "重跑" not in markdown_of(rig.last_sent())
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.harness.run_deferred()
    assert rig.harness.runner.calls == []


def test_modifying_a_failing_job_reruns_it(rig: Rig) -> None:  # noqa: F811
    fail_once(rig, "a")
    modified = (
        'id: a\nname: Alpha\ntype: command\nschedule: "0 * * * *"\ncommand: ["echo", "fixed"]\n'
    )

    rig.control.propose_edit(CHAT, EditKind.MODIFY, modified, job_id="a")
    assert "确认后会立即重跑一次" in markdown_of(rig.last_sent())
    rig.control.answer(CHAT, f"确认 {CODE}")

    assert header_of(rig.last_sent())[0] == "修改后重跑"
    rig.harness.run_deferred()
    assert [call[0] for call in rig.harness.runner.calls] == ["a"]


def test_disabling_a_failing_job_promises_and_does_no_rerun(rig: Rig) -> None:  # noqa: F811
    fail_once(rig, "a")
    paused = (
        'id: a\nname: Alpha\ntype: command\nschedule: "0 * * * *"\n'
        'command: ["echo", "fixed"]\nenabled: false\n'
    )

    rig.control.propose_edit(CHAT, EditKind.MODIFY, paused, job_id="a")
    assert "重跑" not in markdown_of(rig.last_sent())
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.harness.run_deferred()
    assert rig.harness.runner.calls == []


def test_the_rerun_follows_the_card_not_later_history(rig: Rig) -> None:  # noqa: F811
    modified = 'id: a\nname: Alpha\ntype: command\nschedule: "0 * * * *"\ncommand: ["echo", "x"]\n'

    rig.control.propose_edit(CHAT, EditKind.MODIFY, modified, job_id="a")
    assert "重跑" not in markdown_of(rig.last_sent())
    fail_once(rig, "a")
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.harness.run_deferred()
    assert rig.harness.runner.calls == []


def test_a_discussion_is_started_for_the_failed_job(rig: Rig) -> None:  # noqa: F811
    run_id = fail_once(rig, "a")

    rig.control.handle_action(click(discuss_value("a", run_id)))

    assert rig.discussed_jobs == ["a"]
