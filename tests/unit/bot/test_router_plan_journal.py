from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import config
import personas
from agent.history import history
from agent.planner import _persisted_plans, _plans_lock
from bot import callbacks, router, transport
from plans import journal as plan_journal
from tests.unit.plans.test_journal import CREATED, Rig, build_rig

CHAT = "c-journal"
OWNER = "ou_owner"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)
    monkeypatch.setattr(callbacks, "send_reply", MagicMock())
    monkeypatch.setattr(personas, "routing_suggestion", lambda content: None)
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()
    with _plans_lock:
        _persisted_plans.clear()
    history.pop(CHAT, None)
    yield
    plan_journal.install(None)
    with _plans_lock:
        _persisted_plans.clear()
    history.pop(CHAT, None)


@pytest.fixture
def rig() -> Rig:
    built = build_rig()
    built.journal.prepare()
    built.drain()
    plan_journal.install(built.journal)
    return built


def planning_agent(*, pause: bool, reply: str = "计划已列出，回复确认开始") -> MagicMock:
    def run(*args: Any, **options: Any) -> str:
        options["on_plan"](["读日历", "写文档"], auto_confirmed=not pause)
        if pause:
            with _plans_lock:
                _persisted_plans[CHAT] = {"steps": ["x"], "total_steps": 1, "confirmed": False}
        return reply

    return MagicMock(side_effect=run)


def process(content: str = "帮我写周报") -> MagicMock:
    reply = MagicMock()
    with patch.object(router, "send_reply", reply):
        router._process_message("req", CHAT, OWNER, content=content, message_id="m")
    return reply


def headlines(rig: Rig) -> list[str]:
    rig.drain()
    return [text.split("\n")[0].split(" · ", 2)[-1] for text in rig.texts()]


def last_reply(reply: MagicMock) -> str:
    text: str = reply.call_args_list[-1][0][1]
    return text


def test_a_plan_waiting_for_confirmation_is_recorded_with_its_request(rig: Rig) -> None:
    with patch("agent.run", planning_agent(pause=True)):
        reply = process()

    assert headlines(rig) == ["待确认"]
    assert "> 帮我写周报" in rig.texts()[0]
    assert rig.journal.has_open_plan(CHAT)
    assert last_reply(reply).endswith(f"[执行记录]({CREATED.url})")


def test_a_finished_task_records_its_reply_as_the_result(rig: Rig) -> None:
    with patch("agent.run", planning_agent(pause=False, reply="周报写好了")):
        reply = process()

    assert headlines(rig) == ["自动执行", "#1 ✅ 完成"]
    assert "> 周报写好了" in rig.texts()[1]
    assert not rig.journal.has_open_plan(CHAT)
    assert last_reply(reply).startswith("周报写好了")
    assert CREATED.url in last_reply(reply)


def test_a_failed_task_records_the_failure(rig: Rig) -> None:
    def run(*args: Any, **options: Any) -> str:
        options["on_plan"](["写文档"], auto_confirmed=True)
        raise RuntimeError("doc api down")

    with patch("agent.run", MagicMock(side_effect=run)):
        process()

    assert headlines(rig) == ["自动执行", "#1 ❌ 失败"]
    assert "RuntimeError" in rig.texts()[1]


def test_a_reply_without_a_plan_is_left_alone(rig: Rig) -> None:
    with patch("agent.run", return_value="你好"):
        reply = process()

    assert headlines(rig) == []
    assert last_reply(reply) == "你好"


def test_without_a_journal_the_reply_is_unchanged() -> None:
    with patch("agent.run", planning_agent(pause=False, reply="好了")):
        reply = process()

    assert last_reply(reply) == "好了"


def send(content: str, message_id: str) -> None:
    router.handle_message(
        {"chat_id": CHAT, "sender_id": OWNER, "content": content, "message_id": message_id}
    )


def pending_plan(rig: Rig) -> None:
    rig.journal.plan_proposed(CHAT, request="帮我写周报", steps=["写文档"], auto_confirmed=False)
    with _plans_lock:
        _persisted_plans[CHAT] = {"steps": ["写文档"], "total_steps": 1, "confirmed": False}
    history[CHAT] = [{"role": "user", "content": "帮我写周报"}]


@pytest.mark.parametrize(
    ("answer", "recorded"),
    [
        ("确认", "#1 你确认了，开始执行"),
        ("算了", "#1 你取消了这个计划"),
        ("第二步改成发邮件", "#1 你要求调整，已按新要求重新规划"),
    ],
)
def test_the_answer_to_a_pending_plan_is_recorded(rig: Rig, answer: str, recorded: str) -> None:
    pending_plan(rig)

    with patch.object(router, "_run_task"), patch.object(router, "send_reply"):
        send(answer, f"m-{answer}")

    assert headlines(rig) == ["待确认", recorded]


@pytest.mark.parametrize("intent", ["cancel", "supplement", "new_task"])
def test_stopping_a_running_planned_task_records_it_as_cancelled(rig: Rig, intent: str) -> None:
    rig.journal.plan_proposed(CHAT, request="帮我写周报", steps=["写文档"], auto_confirmed=True)
    with router._tasks_lock:
        router._active_tasks[CHAT] = router._ChatTask(
            cancel_event=threading.Event(), original_message="帮我写周报", request_id="r0"
        )

    with (
        patch.object(router, "classify_intent", return_value=intent),
        patch.object(router, "_run_task"),
        patch.object(router, "send_reply"),
    ):
        send("换成写月报吧，别写周报了", "m-stop")

    assert headlines(rig) == ["自动执行", "#1 ⏹️ 已取消"]
    assert not rig.journal.has_open_plan(CHAT)


def test_a_high_risk_pause_keeps_the_plan_open(rig: Rig) -> None:
    pause = "⚠️ 即将执行: 删除文件 a.txt\n确认后我将继续执行。"
    with patch("agent.run", planning_agent(pause=False, reply=pause)):
        reply = process()

    assert headlines(rig) == ["自动执行"]
    assert rig.journal.has_open_plan(CHAT)
    assert CREATED.url in last_reply(reply)


def test_a_broken_journal_does_not_break_the_task(rig: Rig) -> None:
    def refuse(work: Any) -> None:
        raise RuntimeError("cannot schedule new futures after shutdown")

    rig.journal._submit = refuse
    with patch("agent.run", planning_agent(pause=False, reply="周报写好了")):
        reply = process()

    assert last_reply(reply).startswith("周报写好了")
