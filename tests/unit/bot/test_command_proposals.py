from __future__ import annotations

from pathlib import Path

import pytest

from local_files.commands import CommandOutcome, CommandRequest
from tests.unit.bot.test_job_control import CHAT, CODE, Rig, click, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import buttons_of, header_of, markdown_of


def request_in(tmp_path: Path, command: str = "echo hello") -> CommandRequest:
    return CommandRequest(command, tmp_path, 5)


def test_a_command_is_only_proposed(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    reply = rig.control.propose_command(CHAT, request_in(tmp_path, "touch made.txt"))

    text = markdown_of(rig.last_sent())
    assert header_of(rig.last_sent())[0] == "确认执行这条命令？"
    assert f"**目录** `{tmp_path}` · **超时** 5 分钟" in text
    assert "touch made.txt" in text
    assert f"回复「确认 {CODE}」" in text
    assert CODE not in reply
    assert "还没有执行" in reply
    assert not (tmp_path / "made.txt").exists()


def test_the_code_runs_it_and_reports_the_result(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path))

    rig.control.answer(CHAT, f"确认 {CODE}")

    assert [header_of(card)[:2] for _, card in rig.channel.sent[1:]] == [
        ("命令开始执行", "blue"),
        ("命令执行完成", "green"),
    ]
    assert "退出码 0\nhello" in markdown_of(rig.last_sent())
    assert rig.control.command_results().endswith(
        f"在 {tmp_path} 执行\n$ echo hello\n退出码 0\nhello\n"
    )


def test_a_failing_command_is_reported_in_red(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path, "exit 2"))
    [confirm, _] = buttons_of(rig.last_sent())

    rig.control.handle_action(click(confirm[1]))

    assert confirm[0] == "确认执行命令"
    assert header_of(rig.last_updated())[0] == "命令开始执行"
    assert header_of(rig.last_sent())[:2] == ("命令执行失败", "red")


def test_a_bare_confirm_does_not_run_it(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path, "touch made.txt"))

    rig.control.answer(CHAT, "确认")

    assert "「确认执行命令」卡片：" in markdown_of(rig.last_sent())
    assert not (tmp_path / "made.txt").exists()
    assert rig.pending.current(CHAT) is not None


def test_cancelling_runs_nothing(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path, "touch made.txt"))

    rig.control.answer(CHAT, "取消")

    assert header_of(rig.last_sent())[0] == "已取消执行命令"
    assert not (tmp_path / "made.txt").exists()
    assert rig.control.command_results() == "还没有执行过命令（或 larkBot 重启过）"


def test_a_failed_card_proposes_nothing(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.channel.send_works = False

    reply = rig.control.propose_command(CHAT, request_in(tmp_path))

    assert CODE not in reply
    assert "没有提议" in reply
    assert rig.pending.current(CHAT) is None


def test_a_crash_while_running_is_still_reported(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    def explode(request: CommandRequest) -> CommandOutcome:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")

    rig.control._run_command = explode
    rig.control.propose_command(CHAT, request_in(tmp_path))

    rig.control.answer(CHAT, f"确认 {CODE}")

    assert header_of(rig.last_sent())[:2] == ("命令执行失败", "red")
    assert "UnicodeDecodeError" in rig.control.command_results()


def test_the_model_sees_output_with_secrets_masked(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path, "echo TOKEN=abcdef123456"))

    rig.control.answer(CHAT, f"确认 {CODE}")

    assert "abcdef123456" in markdown_of(rig.last_sent())
    assert rig.control.command_results().endswith("TOKEN=[已打码]\n")


@pytest.mark.parametrize(
    ("command", "exit_line"), [("echo hello", "退出码 0"), ("exit 3", "退出码 3")]
)
def test_the_chat_picks_up_once_the_command_finishes(
    rig: Rig,  # noqa: F811
    tmp_path: Path,
    command: str,
    exit_line: str,
) -> None:
    rig.control.propose_command(CHAT, request_in(tmp_path, command))
    assert rig.continued == []

    rig.control.answer(CHAT, f"确认 {CODE}")

    [(chat_id, text)] = rig.continued
    assert chat_id == CHAT
    assert exit_line in text
    assert "get_command_results" in text
    assert "不要重复执行" in text


def test_a_command_without_an_exit_code_says_so(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control._run_command = lambda request: CommandOutcome(None, "超过 5 分钟没跑完，已停止")
    rig.control.propose_command(CHAT, request_in(tmp_path))

    rig.control.answer(CHAT, f"确认 {CODE}")

    [(_, text)] = rig.continued
    assert "没有正常结束" in text


def test_a_cancelled_command_does_not_resume_the_chat(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_command(CHAT, request_in(tmp_path))

    rig.control.answer(CHAT, "取消")

    assert rig.continued == []
