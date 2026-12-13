from __future__ import annotations

import logging
from typing import Any

from agent.planner import awaits_answer as plan_awaits_answer
from bot import job_control, router, transport
from shared.confirmation import TRIMMED, Answer, is_confirmation, parse_confirmation

DELIVERY_KEYS = ("message_id", "event_id")
PLAN_ANSWERS = {"执行计划": "执行", "确认计划": "执行", "取消计划": "取消"}
BOTH_WAITING_REPLY = (
    "现在有两件事在等你确认：上面的计划，和一张任务卡片。"
    "任务卡片请点卡片上的按钮；计划请回复「执行计划」或「取消计划」。"
)

logger = logging.getLogger(__name__)


def handle_event(event: dict[str, Any]) -> None:
    try:
        _route(event)
    except Exception:
        logger.exception("bot.inbox_failed message_id=%s", event.get("message_id"))


def _route(event: dict[str, Any]) -> None:
    control = job_control.installed()
    chat_id = str(event.get("chat_id") or "")
    content = str(event.get("content") or "")
    sender_id = str(event.get("sender_id") or "")
    if control is None or not control.awaits_answer(sender_id, chat_id) or _redelivered(event):
        router.handle_message(event)
        return
    if plan_awaits_answer(chat_id) and not control.is_coded_answer(chat_id, content):
        _answer_beside_a_plan(event, control, chat_id=chat_id, content=content)
        return
    if control.is_answer(chat_id, content):
        if _first_delivery(event):
            control.answer(chat_id, content)
        return
    control.discard(chat_id)
    router.handle_message(event)


def _answer_beside_a_plan(
    event: dict[str, Any], control: job_control.JobControl, *, chat_id: str, content: str
) -> None:
    plan_answer = PLAN_ANSWERS.get(content.strip(TRIMMED))
    if plan_answer is not None:
        router.handle_message({**event, "content": plan_answer})
        return
    answering = (
        control.is_answer(chat_id, content) or parse_confirmation(content) is not Answer.OTHER
    )
    if not answering and not is_confirmation(content):
        router.handle_message(event)
        return
    if _first_delivery(event):
        transport.send_reply(chat_id, BOTH_WAITING_REPLY)


def _redelivered(event: dict[str, Any]) -> bool:
    return any(transport.seen(str(event.get(key) or "")) for key in DELIVERY_KEYS)


def _first_delivery(event: dict[str, Any]) -> bool:
    duplicates = [transport.dedup_check(str(event.get(key) or "")) for key in DELIVERY_KEYS]
    return not any(duplicates)
