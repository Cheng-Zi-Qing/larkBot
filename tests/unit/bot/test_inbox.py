from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest

import bot.router
from agent.planner import PlanState, clear_persisted_plan
from bot import inbox, job_control, transport
from jobs.change import ChangeKind, EditKind, JobChange
from tests.unit.bot.test_job_control import CHAT, CODE, OWNER, Rig, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import header_of


@pytest.fixture
def routed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:  # noqa: F811
    forwarded: list[dict[str, Any]] = []
    monkeypatch.setattr(bot.router, "handle_message", forwarded.append)
    job_control.install(rig.control)
    yield forwarded
    job_control.install(None)


def message(content: str, *, message_id: str, sender_id: str = OWNER) -> dict[str, Any]:
    return {
        "chat_id": CHAT,
        "sender_id": sender_id,
        "content": content,
        "message_id": message_id,
        "event_id": f"ev-{message_id}",
    }


def test_without_a_proposal_everything_goes_to_the_router(routed: list[dict[str, Any]]) -> None:
    event = message("确认", message_id="om-inbox-1")

    inbox.handle_event(event)

    assert routed == [event]


def test_confirm_with_a_proposal_is_handled_here(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    inbox.handle_event(message("确认", message_id="om-inbox-2"))

    assert routed == []
    assert rig.job_ids() == ["b"]
    assert header_of(rig.last_sent())[0] == "已删除：Alpha"


def test_a_redelivered_confirmation_is_marked_seen_for_the_router(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))
    inbox.handle_event(message("确认", message_id="om-inbox-3"))

    assert transport.dedup_check("om-inbox-3") is True
    assert transport.dedup_check("ev-om-inbox-3") is True


def test_a_duplicate_answer_is_not_applied(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    transport.dedup_check("om-inbox-4")
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    event = message("确认", message_id="om-inbox-4")

    inbox.handle_event(event)

    assert rig.job_ids() == ["a", "b"]
    assert routed == [event]


def test_other_text_drops_the_proposal_and_reaches_the_agent(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    event = message("这个任务是干嘛的", message_id="om-inbox-5")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.pending.current(CHAT) is None


def test_a_stranger_cannot_answer(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    event = message("确认", message_id="om-inbox-6", sender_id="ou_stranger")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.job_ids() == ["a", "b"]


def test_without_jobs_everything_goes_to_the_router(routed: list[dict[str, Any]]) -> None:
    job_control.install(None)
    event = message("确认", message_id="om-inbox-7")

    inbox.handle_event(event)

    assert routed == [event]


def test_a_redelivered_request_does_not_drop_the_proposal_it_produced(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    transport.dedup_check("om-inbox-8")
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    event = message("把 Alpha 删掉", message_id="om-inbox-8")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.pending.current(CHAT) is not None


def test_a_failure_while_answering_is_logged(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))

    def explode(chat_id: str, text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(rig.control, "answer", explode)

    with caplog.at_level(logging.ERROR):
        inbox.handle_event(message("确认", message_id="om-inbox-9"))

    assert "bot.inbox_failed" in caplog.text


def test_a_plain_confirm_for_an_edit_stays_with_the_proposal(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose_edit(
        CHAT,
        EditKind.ADD,
        'id: brief\nname: 早报\ntype: agent\nschedule: "0 8 * * *"\nprompt: x\n',
        job_id="",
    )

    inbox.handle_event(message("确认", message_id="m-edit"))

    assert routed == []
    assert rig.pending.current(CHAT) is not None
    assert [job.id for job in rig.harness.source.current().jobs] == ["a", "b"]


@pytest.fixture
def plan_waiting() -> Iterator[None]:
    plan = PlanState(steps=["修改脚本"], total_steps=1, confirmed=False)
    plan.persist(CHAT)
    yield
    clear_persisted_plan(CHAT)


@pytest.mark.usefixtures("plan_waiting")
@pytest.mark.parametrize("answer", ["执行", "确认", "好的", "取消"])
def test_a_plain_answer_with_a_plan_and_a_card_waiting_asks_which(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    replies: list[tuple[str, str]] = []
    monkeypatch.setattr(
        transport, "send_reply", lambda chat_id, text: replies.append((chat_id, text))
    )
    rig.control.propose(CHAT, JobChange(ChangeKind.RUN, "b"))

    inbox.handle_event(message(answer, message_id=f"m-both-{answer}"))

    assert routed == []
    assert replies == [(CHAT, inbox.BOTH_WAITING_REPLY)]
    assert rig.harness.runner.calls == []
    assert rig.pending.current(CHAT) is not None


@pytest.mark.usefixtures("plan_waiting")
@pytest.mark.parametrize(("answer", "forwarded"), [("执行计划", "执行"), ("取消计划。", "取消")])
def test_naming_the_plan_answers_the_plan(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
    answer: str,
    forwarded: str,
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.RUN, "b"))

    inbox.handle_event(message(answer, message_id="m-plan"))

    assert [event["content"] for event in routed] == [forwarded]
    assert rig.pending.current(CHAT) is not None


@pytest.mark.usefixtures("plan_waiting")
def test_other_talk_with_a_plan_waiting_reaches_the_agent_and_keeps_the_card(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.RUN, "b"))
    event = message("先把第二步改成只读", message_id="m-adjust")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.pending.current(CHAT) is not None


@pytest.mark.usefixtures("plan_waiting")
def test_a_coded_answer_still_reaches_the_job_card(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose_edit(
        CHAT,
        EditKind.ADD,
        'id: brief\nname: 早报\ntype: agent\nschedule: "0 8 * * *"\nprompt: x\n',
        job_id="",
    )

    inbox.handle_event(message(f"确认 {CODE}", message_id="m-coded"))

    assert routed == []
    assert [job.id for job in rig.harness.source.current().jobs] == ["a", "b", "brief"]
