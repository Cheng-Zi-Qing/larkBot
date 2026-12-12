from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

import config
from agent.planner import PlanState, _persisted_plans, _plans_lock
from bot import callbacks, router, transport

CHAT = "c-concurrency"
OWNER = "ou_owner"
QUICK_SECONDS = 1.0


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)
    routing = ThreadPoolExecutor(max_workers=router.ROUTING_WORKERS)
    tasks = ThreadPoolExecutor(max_workers=router.TASK_WORKERS)
    monkeypatch.setattr(router, "_executor", routing)
    monkeypatch.setattr(router, "_task_executor", tasks)
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()
    with _plans_lock:
        _persisted_plans.clear()
    yield
    routing.shutdown(wait=True)
    tasks.shutdown(wait=True)
    with router._tasks_lock:
        router._active_tasks.clear()
    with _plans_lock:
        _persisted_plans.clear()


def event(content: str, message_id: str) -> dict[str, str]:
    return {"chat_id": CHAT, "sender_id": OWNER, "content": content, "message_id": message_id}


def wait_until_idle() -> None:
    deadline = time.monotonic() + QUICK_SECONDS * 5
    while time.monotonic() < deadline:
        with router._tasks_lock:
            if not router._active_tasks:
                return
        time.sleep(0.02)


def hitl_pause() -> None:
    plan = PlanState(steps=["发消息"], confirmed=True, total_steps=1)
    plan.pending_calls = ["send_message:abc"]
    plan.persist(CHAT)


def test_confirming_a_high_risk_pause_approves_it_and_resumes_with_history() -> None:
    hitl_pause()

    with patch.object(router, "_run_task") as run, patch.object(router, "send_reply"):
        router.handle_message(event("确认", "m1"))

    with _plans_lock:
        saved = dict(_persisted_plans[CHAT])
    assert saved["approved_calls"] == ["send_message:abc"]
    assert saved["pending_calls"] == []
    assert run.call_args.kwargs["clear_history"] is False


@pytest.mark.parametrize("reply", ["先别执行", "取消", "算了，别发了"])
def test_holding_off_a_high_risk_pause_drops_it(reply: str) -> None:
    hitl_pause()

    with patch.object(router, "_run_task") as run, patch.object(router, "send_reply") as sent:
        router.handle_message(event(reply, "m2"))

    assert CHAT not in _persisted_plans
    run.assert_not_called()
    assert sent.call_args[0][1] == router.PLAN_CANCELLED_REPLY


def test_two_messages_at_once_start_one_task() -> None:
    entered = threading.Event()
    release = threading.Event()

    def slow_agent(*args: object, **options: object) -> str:
        entered.set()
        release.wait(QUICK_SECONDS * 5)
        return "好了"

    def slow_check(chat_id: str) -> bool:
        time.sleep(0.2)
        return False

    with (
        patch("agent.run", side_effect=slow_agent) as agent_run,
        patch.object(router, "_plan_awaits_answer", side_effect=slow_check),
        patch.object(router, "classify_intent", return_value="status"),
        patch.object(router, "send_reply"),
        patch.object(callbacks, "send_reply"),
    ):
        threads = [
            threading.Thread(target=router.handle_message, args=(event(text, f"m-{text}"),))
            for text in ("帮我写周报", "帮我写月报")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(QUICK_SECONDS * 5)
        entered.wait(QUICK_SECONDS * 5)
        release.set()
        wait_until_idle()

    assert agent_run.call_count == 1


def test_routing_has_its_own_threads_so_a_cancel_gets_through_busy_tasks() -> None:
    release = threading.Event()
    blockers = [router._task_executor.submit(release.wait, 10) for _ in range(router.TASK_WORKERS)]
    routed = threading.Event()
    try:
        router._executor.submit(routed.set)
        assert routed.wait(QUICK_SECONDS)
    finally:
        release.set()
        for blocker in blockers:
            blocker.result(QUICK_SECONDS * 5)
    assert router._executor is not router._task_executor
