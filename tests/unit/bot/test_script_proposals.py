from __future__ import annotations

from pathlib import Path

from jobs.change import EditKind
from jobs.model import RunTrigger
from tests.unit.bot.test_job_control import CHAT, CODE, Rig, click, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import buttons_of, header_of, markdown_of

SCRIPT = "#!/bin/zsh\nset -e\ncd ~/Workspace/x-stats\nnode sync.mjs\n"


def script_path(tmp_path: Path, name: str = "run.sh") -> Path:
    return tmp_path / "scripts" / "x-stats" / name


def script_job(path: Path) -> str:
    return f"""\
id: x-stats
name: 同步数据
type: command
schedule: "0 9 * * *"
command: ["/bin/zsh", "{path}"]
"""


def test_a_new_script_is_shown_whole_and_waits_for_the_code(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    reply = rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)

    text = markdown_of(rig.last_sent())
    assert header_of(rig.last_sent())[:2] == ("确认写入脚本？", "orange")
    assert f"**文件** `{script_path(tmp_path)}` · **共 4 行**" in text
    assert "node sync.mjs" in text
    assert f"回复「确认 {CODE}」" in text
    assert CODE not in reply
    assert str(script_path(tmp_path)) in reply
    assert not script_path(tmp_path).exists()


def test_the_code_writes_the_script(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)

    rig.control.answer(CHAT, f"确认 {CODE}")

    assert script_path(tmp_path).read_text(encoding="utf-8") == SCRIPT
    assert header_of(rig.last_sent())[:2] == ("已写入脚本：run.sh", "green")
    assert rig.control.script_text("x-stats") == f"{script_path(tmp_path)}\n{SCRIPT}"


def test_a_change_shows_the_changed_lines(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.control.propose_script(
        CHAT, "x-stats", "run.sh", content=SCRIPT.replace("node sync.mjs", "node sync.mjs --all")
    )
    [confirm, _] = buttons_of(rig.last_sent())
    rig.control.handle_action(click(confirm[1]))

    assert confirm[0] == "确认修改脚本"
    card = rig.channel.sent[-1][1]
    assert header_of(card)[0] == "确认修改脚本？"
    assert "-node sync.mjs\n+node sync.mjs --all" in markdown_of(card)
    assert "**写入后的全文**" in markdown_of(card)
    assert "node sync.mjs --all" in script_path(tmp_path).read_text(encoding="utf-8")


def test_a_bare_confirm_writes_nothing(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)

    rig.control.answer(CHAT, "确认")

    assert "「确认写入脚本」卡片（`x-stats/run.sh`）" in markdown_of(rig.last_sent())
    assert not script_path(tmp_path).exists()


def test_bad_scripts_are_not_proposed(rig: Rig) -> None:  # noqa: F811
    escaping = rig.control.propose_script(CHAT, "x-stats", "../run.sh", content=SCRIPT)
    hidden = rig.control.propose_script(
        CHAT, "x-stats", "run.sh", content="echo " + chr(0x202E) + "\n"
    )

    assert escaping.startswith("没法写脚本：文件名只能用")
    assert hidden.startswith("没法写脚本：脚本里不能有看不见的")
    assert rig.channel.sent == []


def test_a_failed_card_writes_nothing(rig: Rig) -> None:  # noqa: F811
    rig.channel.send_works = False

    reply = rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)

    assert "没有提议" in reply
    assert rig.pending.current(CHAT) is None


def test_adding_a_job_that_runs_its_script_starts_a_trial_run(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.control.propose_edit(CHAT, EditKind.ADD, script_job(script_path(tmp_path)), job_id="")
    rig.control.answer(CHAT, f"确认 {CODE}")

    assert [header_of(card)[0] for _, card in rig.channel.sent[-2:]] == [
        "已新增：同步数据",
        "新任务开始试跑",
    ]
    assert "已开始试跑一次" in markdown_of(rig.last_sent())
    rig.harness.run_deferred()
    assert rig.harness.runner.calls == [("x-stats", "run-1", RunTrigger.MANUAL)]


def test_adding_an_ordinary_job_does_not_run_it(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, script_job(Path("/usr/local/bin/x")), job_id="")

    rig.control.answer(CHAT, f"确认 {CODE}")

    assert header_of(rig.last_sent())[0] == "已新增：同步数据"
    rig.harness.run_deferred()
    assert rig.harness.runner.calls == []


def test_a_disabled_script_job_is_not_run(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.control.propose_edit(
        CHAT, EditKind.ADD, script_job(script_path(tmp_path)) + "enabled: false\n", job_id=""
    )
    assert "确认新增后会立即试跑一次" not in markdown_of(rig.last_sent())
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.harness.run_deferred()
    assert rig.harness.runner.calls == []


def test_the_add_card_says_it_will_run_at_once(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    rig.control.propose_script(CHAT, "x-stats", "run.sh", content=SCRIPT)
    rig.control.answer(CHAT, f"确认 {CODE}")

    rig.control.propose_edit(CHAT, EditKind.ADD, script_job(script_path(tmp_path)), job_id="")

    assert "**确认新增后会立即试跑一次，不等计划时间。**" in markdown_of(rig.last_sent())


def test_the_model_sees_scripts_with_secrets_masked(rig: Rig, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "scripts" / "x-stats"
    folder.mkdir(parents=True)
    (folder / "run.sh").write_text("TOKEN=abcdef123456\n", encoding="utf-8")

    assert rig.control.script_text("x-stats").endswith("TOKEN=[已打码]\n")
