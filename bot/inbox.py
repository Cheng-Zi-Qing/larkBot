from __future__ import annotations

from typing import Any

from bot import job_control, router, transport

DELIVERY_KEYS = ("message_id", "event_id")


def handle_event(event: dict[str, Any]) -> None:
    control = job_control.installed()
    chat_id = str(event.get("chat_id") or "")
    content = str(event.get("content") or "")
    sender_id = str(event.get("sender_id") or "")
    if control is not None and control.wants_answer(sender_id, chat_id, content):
        if _first_delivery(event):
            control.answer(chat_id, content)
        return
    router.handle_message(event)


def _first_delivery(event: dict[str, Any]) -> bool:
    duplicates = [transport.dedup_check(str(event.get(key) or "")) for key in DELIVERY_KEYS]
    return not any(duplicates)
