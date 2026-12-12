from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import bot
from agent import loop
from agent.approvals import call_signature
from agent.executor import execute_round
from agent.gate import RoundType, classify_round
from agent.planner import (
    PlanState,
    _persisted_plans,
    _plans_lock,
    _user_pre_confirmed,
    approve_pending,
    awaits_answer,
)
from tools import ToolResult

CHAT = "c-approval"
MARKER = "⚠️ 即将执行: 发送消息\n确认后我将继续执行。"
SEND_TO_A = {"chat_id": "oc_a", "text": "周报"}
SEND_TO_B = {"chat_id": "oc_b", "text": "周报"}


def call(name: str, arguments: dict[str, str], call_id: str = "t1") -> SimpleNamespace:
    return SimpleNamespace(id=call_id, name=name, input=arguments)


def confirmed_plan() -> PlanState:
    return PlanState(steps=["发消息"], confirmed=True, total_steps=1)


@pytest.fixture(autouse=True)
def clean_plans() -> Iterator[None]:
    assert callable(bot.main)
    with _plans_lock:
        _persisted_plans.clear()
    yield
    with _plans_lock:
        _persisted_plans.clear()


def test_an_unapproved_high_risk_call_pauses_even_after_a_confirm_word() -> None:
    messages = [
        {"role": "assistant", "content": MARKER},
        {"role": "user", "content": "确认"},
    ]

    disposition = classify_round(
        [call("send_message", SEND_TO_A)], confirmed_plan(), set(), messages
    )

    assert disposition is RoundType.HITL_PAUSE


def test_an_approved_call_runs_but_another_recipient_pauses() -> None:
    approved = {call_signature("send_message", SEND_TO_A)}

    assert (
        classify_round([call("send_message", SEND_TO_A)], confirmed_plan(), approved, [])
        is RoundType.TOOL_EXEC
    )
    assert (
        classify_round([call("send_message", SEND_TO_B)], confirmed_plan(), approved, [])
        is RoundType.HITL_PAUSE
    )


def test_an_approval_is_used_once() -> None:
    approved = {call_signature("send_message", SEND_TO_A)}
    with (
        patch("agent.executor.execute_tool", return_value=ToolResult(output="ok", success=True)),
        patch("agent.executor.memory"),
    ):
        execute_round(
            "r", CHAT, "ou", [call("send_message", SEND_TO_A)], approved, [], {}, 0, 1, []
        )

    assert approved == set()
    assert (
        classify_round([call("send_message", SEND_TO_A)], confirmed_plan(), approved, [])
        is RoundType.HITL_PAUSE
    )


def test_a_failed_call_keeps_its_approval_for_a_retry() -> None:
    approved = {call_signature("send_message", SEND_TO_A)}
    with (
        patch("agent.executor.execute_tool", return_value=ToolResult(output="x", success=False)),
        patch("agent.executor.memory"),
    ):
        execute_round(
            "r", CHAT, "ou", [call("send_message", SEND_TO_A)], approved, [], {}, 0, 1, []
        )

    assert approved == {call_signature("send_message", SEND_TO_A)}


def test_a_pause_records_exactly_the_calls_waiting_for_the_owner() -> None:
    plan = confirmed_plan()
    calls = [call("send_message", SEND_TO_A, "t1"), call("read_doc", {"doc": "x"}, "t2")]
    with (
        patch.object(loop, "_append_tool_results"),
        patch.object(loop, "memory"),
        patch("agent.executor.execute_tool", return_value=ToolResult(output="ok", success=True)),
        patch("agent.executor.memory"),
    ):
        reply = loop._handle_hitl_pause(
            MagicMock(), [], calls, plan, set(), {}, "s", CHAT, "ou", "r"
        )

    assert reply is not None
    assert reply.startswith("⚠️ 即将执行")
    assert plan.pending_calls == [call_signature("send_message", SEND_TO_A)]


def test_the_owner_answer_approves_only_the_waiting_calls() -> None:
    plan = confirmed_plan()
    plan.pending_calls = [call_signature("send_message", SEND_TO_A)]
    plan.persist(CHAT)
    assert awaits_answer(CHAT)

    approve_pending(CHAT)
    resumed = PlanState()
    resumed.restore(CHAT)

    assert not awaits_answer(CHAT)
    assert resumed.approved_calls == [call_signature("send_message", SEND_TO_A)]
    assert resumed.pending_calls == []


def test_a_plan_waiting_for_confirmation_awaits_an_answer() -> None:
    PlanState(steps=["写文档"], confirmed=False).persist(CHAT)

    assert awaits_answer(CHAT)
    approve_pending(CHAT)
    assert not awaits_answer(CHAT)


@pytest.mark.parametrize(
    ("reply", "confirmed"),
    [("确认", True), ("好的，执行吧", True), ("先别执行", False), ("好的，帮我查日程", False)],
)
def test_a_resubmitted_plan_is_pre_confirmed_only_by_a_real_confirmation(
    reply: str, confirmed: bool
) -> None:
    messages = [{"role": "assistant", "content": MARKER}, {"role": "user", "content": reply}]

    assert _user_pre_confirmed(messages) is confirmed
