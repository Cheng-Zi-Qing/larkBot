"""bot/commands.py — 斜杠命令处理。"""

from __future__ import annotations

from dataclasses import dataclass

import hooks
import personas
from bot import jobs_commands
from bot.transport import send_reply


@dataclass
class ForwardEvent:
    """commands 需要 router 转发的消息"""

    chat_id: str
    content: str
    sender_id: str = ""


_ASSIS_MAP = {
    "/assis-a": "analyst",
    "/assis-p": "pm",
    "/assis-r": "reviewer",
    "/assis": "assistant",
}
_RETIRED_PERSONA_COMMANDS = ("/assis-o", "/ops")
NO_SUCH_PERSONA = (
    "没有这个角色。现有角色：{names}。说「切换到」加角色名就能换，比如「切换到产品经理」。"
)


def no_such_persona_reply() -> str:
    return NO_SUCH_PERSONA.format(names="、".join(personas.list_all().values()))


def handle(
    content: str, chat_id: str, request_id: str, *, sender_id: str = ""
) -> ForwardEvent | None:
    jobs_reply = jobs_commands.reply_for(content)
    if jobs_reply is not None:
        send_reply(chat_id, jobs_reply)
        return None
    if _is_retired_persona(content):
        send_reply(chat_id, no_such_persona_reply())
        return None
    return _handle_builtin(content, chat_id, request_id, sender_id=sender_id)


def _is_retired_persona(content: str) -> bool:
    command = content.strip().lower().split(" ", 1)[0]
    return command in _RETIRED_PERSONA_COMMANDS


def _handle_builtin(
    content: str, chat_id: str, request_id: str, *, sender_id: str
) -> ForwardEvent | None:
    """
    处理斜杠命令。返回 ForwardEvent 时 router 需要转发消息。
    返回 None 表示命令已处理完毕。
    """
    cmd = content.strip().lower()

    # /assis* aliases: map to persona key and optionally forward remaining text
    for prefix, persona_key in _ASSIS_MAP.items():
        if cmd == prefix or cmd.startswith(prefix + " "):
            name = personas.switch(persona_key).name
            remainder = content.strip()[len(prefix) :].strip()
            if remainder:
                send_reply(chat_id, f"已切换为: {name}")
                return ForwardEvent(chat_id=chat_id, content=remainder, sender_id=sender_id)
            else:
                send_reply(chat_id, f"已切换为: {name}")
                return None

    if cmd == "/reload-hooks":
        hooks.reload_custom_hooks()
        send_reply(chat_id, "Hooks reloaded.")
    elif cmd == "/stats":
        name = personas.current_persona().name
        send_reply(chat_id, f"Bot is running. Persona: {name}. Request: {request_id}")
    elif cmd == "/ping":
        send_reply(chat_id, "pong")
    elif cmd == "/role":
        lines = ["当前角色：" + personas.current_persona().name, ""]
        for key, name in personas.list_all().items():
            lines.append(f"  /{key} — {name}")
        lines.append("")
        lines.append("别名：/assis /assis-a /assis-p /assis-r")
        send_reply(chat_id, "\n".join(lines))
    elif personas.get(cmd.lstrip("/")) is not None:
        name = personas.switch(cmd.lstrip("/")).name
        send_reply(chat_id, f"已切换为: {name}")
    else:
        send_reply(chat_id, f"未知命令: {content}\n发送 /role 查看角色列表")

    return None
