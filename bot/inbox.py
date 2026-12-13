from __future__ import annotations

import logging
from typing import Any

from agent.planner import awaits_answer as plan_awaits_answer
from bot import job_control, router, transport

DELIVERY_KEYS = ("message_id", "event_id")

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
        router.handle_message(event)
        return
    if control.is_answer(chat_id, content):
        if _first_delivery(event):
            control.answer(chat_id, content)
        return
    control.discard(chat_id)
    router.handle_message(event)


def _redelivered(event: dict[str, Any]) -> bool:
    return any(transport.seen(str(event.get(key) or "")) for key in DELIVERY_KEYS)


def _first_delivery(event: dict[str, Any]) -> bool:
    duplicates = [transport.dedup_check(str(event.get(key) or "")) for key in DELIVERY_KEYS]
    return not any(duplicates)
