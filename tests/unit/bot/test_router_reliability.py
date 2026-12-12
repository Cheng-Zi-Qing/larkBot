from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import config
from bot import router, transport
from shared import log_context
from shared.result import Err, Ok

CHAT = "c-reliability"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", "ou_owner")
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()
    yield
    with router._tasks_lock:
        router._active_tasks.clear()


def running(request: str, supplements: tuple[str, ...] = ()) -> router._ChatTask:
    task = router._ChatTask(
        cancel_event=threading.Event(),
        original_message=request,
        request_id="req_old",
        supplements=supplements,
    )
    with router._tasks_lock:
        router._active_tasks[CHAT] = task
    return task


def incoming(content: str) -> router._Incoming:
    return router._Incoming(
        request_id="req_new",
        chat_id=CHAT,
        sender_id="ou_owner",
        content=content,
        message_id="om_new",
    )


@pytest.mark.parametrize("content", ["取消", "算了", "不用了"])
def test_a_clear_cancel_is_decided_without_the_llm(content: str) -> None:
    task = running("帮我写周报")

    with (
        patch.object(router, "classify_intent") as classify,
        patch.object(router, "send_reply"),
    ):
        assert router._handled_while_running(incoming(content)) is True

    classify.assert_not_called()
    assert task.cancel_event.is_set()


@pytest.mark.parametrize("content", ["好的", "确认", "先别取消"])
def test_confirmations_and_negated_cancels_are_left_to_the_llm(content: str) -> None:
    running("帮我写周报")

    with (
        patch.object(router, "classify_intent", return_value="status") as classify,
        patch.object(router, "send_reply"),
    ):
        router._handled_while_running(incoming(content))

    classify.assert_called_once()


def test_a_classifier_failure_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch("llm.get_client", side_effect=RuntimeError("model not found")),
        caplog.at_level(logging.WARNING),
    ):
        assert router.classify_intent("旧", "新") == router.FALLBACK_INTENT

    assert "bot.intent_classify_failed" in caplog.text


def test_an_unclear_message_is_still_classified_by_the_llm() -> None:
    running("帮我写周报")

    with (
        patch.object(router, "classify_intent", return_value="status") as classify,
        patch.object(router, "send_reply"),
    ):
        router._handled_while_running(incoming("顺便把标题改一下"))

    classify.assert_called_once_with("帮我写周报", "顺便把标题改一下")


def test_intent_classification_uses_the_fast_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "LLM_FAST_MODEL", "fast-model")
    client = MagicMock()
    client.chat.return_value = MagicMock(text="cancel")

    with patch("llm.get_client", return_value=client):
        assert router.classify_intent("旧", "新") == "cancel"

    assert client.chat.call_args.kwargs["model"] == "fast-model"


def test_the_anthropic_fast_model_defaults_to_haiku() -> None:
    if config.LLM_MODEL.startswith("claude") and not config.ANTHROPIC_BASE_URL:
        assert config._DEFAULT_FAST_MODEL == "claude-haiku-5-5"
    else:
        assert config._DEFAULT_FAST_MODEL == config.LLM_MODEL


def test_supplements_stay_one_level_deep_after_repeated_corrections() -> None:
    task = running("帮我写周报")

    with patch.object(router, "_run_task") as run_task, patch.object(router, "send_reply"):
        router._supplement(incoming("用中文"), task)
        first = run_task.call_args.kwargs
        second_task = running(first["request"], first["supplements"])
        router._supplement(incoming("加上数据"), second_task)

    final = run_task.call_args.kwargs
    assert final["request"] == "帮我写周报"
    assert final["supplements"] == ("用中文", "加上数据")
    assert final["content"] == "帮我写周报\n\n[补充] 用中文\n[补充] 加上数据"
    assert task.cancel_event.is_set()
    assert second_task.cancel_event.is_set()


def test_a_supplemented_task_remembers_the_original_request() -> None:
    with (
        patch.object(router, "_process_message"),
        patch.object(router, "_task_executor") as pool,
    ):
        router._run_task(
            "req_1",
            CHAT,
            "ou_owner",
            content="帮我写周报\n\n[补充] 用中文",
            message_id="om_1",
            request="帮我写周报",
            supplements=("用中文",),
        )
    pool.submit.assert_called_once()
    with router._tasks_lock:
        task = router._active_tasks[CHAT]
    assert task.original_message == "帮我写周报"
    assert task.supplements == ("用中文",)


def test_without_supplements_the_request_is_unchanged() -> None:
    assert router.with_supplements("帮我写周报", ()) == "帮我写周报"


def answer_with(send_result: Any, caplog: pytest.LogCaptureFixture) -> str:
    with (
        patch("agent.run", return_value="周报写好了"),
        patch.object(router, "send_reply", return_value=send_result),
        caplog.at_level(logging.ERROR),
    ):
        router._process_message("req_1", CHAT, "ou_owner", content="帮我写周报", message_id="om_1")
    return caplog.text


def test_a_lost_final_reply_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    text = answer_with(Err("transport.send_failed", "reply rejected"), caplog)

    assert "bot.reply_lost" in text
    assert "transport.send_failed" in text


def test_a_delivered_final_reply_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    assert "bot.reply_lost" not in answer_with(Ok(None), caplog)


def test_the_agent_runs_with_the_request_id_bound_for_logging() -> None:
    seen: list[object] = []

    def record_context(*args: object, **kwargs: object) -> str:
        seen.append(dict(log_context.current()))
        return "好了"

    with patch("agent.run", side_effect=record_context), patch.object(router, "send_reply"):
        router._process_message("req_ctx", CHAT, "ou_owner", content="你好", message_id="om_1")

    assert seen == [{"requestId": "req_ctx"}]
    assert dict(log_context.current()) == {}
