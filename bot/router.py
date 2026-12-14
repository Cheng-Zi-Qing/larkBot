from __future__ import annotations

import logging
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import agent
import config
import llm
import logger as error_log
import personas
from agent import tool_limits
from agent.diagnosis import DISCUSSION_PURPOSE, DISCUSSION_TOOLS
from agent.planner import (
    _CONFIRM_REQUEST_MARKERS,
    approve_pending,
    awaits_answer,
    clear_persisted_plan,
)
from bot import callbacks, commands
from bot.transport import dedup_check, send_reply
from plans import journal as plan_journal
from plans.journal import PlanAnswer, TaskOutcome
from shared import log_context
from shared.confirmation import Answer, is_confirmation, parse_confirmation
from shared.result import Err

_CANCEL_KEYWORDS = (
    "取消",
    "算了",
    "不要了",
    "不用了",
    "不做了",
    "重来",
    "先别",
    "别执行",
    "cancel",
    "stop",
)
INTENTS = ("cancel", "supplement", "confirm", "status", "new_task")
FALLBACK_INTENT = "new_task"
INTENT_MAX_TOKENS = 256
SUPPLEMENT_MARK = "[补充]"
INTENT_EXCERPT_CHARS = 200
TITLE_CHARS = 50
LOG_EXCERPT_CHARS = 80
ERROR_DETAIL_CHARS = 200
CJK_SHORT_MESSAGE = 3
LATIN_SHORT_MESSAGE = 10
CJK_PATTERN = re.compile(r"[一-鿿぀-ヿ가-힯]")
EMPTY_REPLY = "（模型返回为空，请重新描述你的问题）"
PLAN_CANCELLED_REPLY = "⏹️ 已取消计划，你可以重新描述需求。"
PLAN_ADJUSTED_REPLY = "📝 收到调整要求，重新执行。"
PLAN_DOC_FOOTER = "📄 计划和结果已记入[执行记录]({url})"
ROUTING_HINT = "💡 这类问题交给「{name}」可能更好，说「切换到{name}」就行"
PERSONA_SWITCHED_REPLY = "已切换为：{name}"
END_DISCUSSION_WORDS = ("结束讨论", "退出讨论")
NEW_CONVERSATION_WORDS = ("新对话", "开个新对话", "开始新对话", "清空对话")
NEW_CONVERSATION_REPLY = "好，前面的对话不再带着，从下一句话开始是新对话。"
DISCUSSION_ENDED_REPLY = "已结束讨论修复，讨论里还没确认的计划作废，从下一句话起恢复全部工具。"
DISCUSSION_LAPSED_REPLY = (
    "讨论修复已经超过 30 分钟没有动静，自动结束了，讨论里还没确认的计划作废。"
    "要继续修，请重新点「讨论修复」。"
)
DISCUSSION_UNGUARDED_REPLY = "讨论修复没有开始：工具限制没有就绪，请稍后再点一次。"

_INTENT_PROMPT = (
    "你是一个意图分类器。用户之前发了一条消息启动了任务，现在又发了新消息。\n"
    "请判断新消息的意图，只输出一个词：\n"
    "- cancel — 用户想取消/撤回/重来/换个问法\n"
    "- supplement — 用户在补充信息/纠正细节/追加要求（原始任务目标不变）\n"
    "- confirm — 用户在确认执行（如：好的、执行、确认、可以）\n"
    "- status — 用户在打招呼/问在不在/闲聊/不需要任何操作（如：你在么、你是谁、在吗）\n"
    "- new_task — 用户发了一个全新的、与旧任务无关的指令\n\n"
    "旧任务: {old_message}\n"
    "新消息: {new_message}\n\n"
    "只输出 cancel/supplement/confirm/status/new_task 中的一个词。"
)

logger = logging.getLogger(__name__)


@dataclass
class _ChatTask:
    cancel_event: threading.Event
    original_message: str
    request_id: str
    supplements: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Incoming:
    request_id: str
    chat_id: str
    sender_id: str
    content: str
    message_id: str


ROUTING_WORKERS = 2
TASK_WORKERS = 4

_active_tasks: dict[str, _ChatTask] = {}
_tasks_lock = threading.Lock()
_chat_locks: dict[str, threading.RLock] = {}
_chat_locks_guard = threading.Lock()
_executor = ThreadPoolExecutor(max_workers=ROUTING_WORKERS, thread_name_prefix="route")
_task_executor = ThreadPoolExecutor(max_workers=TASK_WORKERS, thread_name_prefix="task")


def _chat_lock(chat_id: str) -> threading.RLock:
    with _chat_locks_guard:
        return _chat_locks.setdefault(chat_id, threading.RLock())


def classify_intent(old_message: str, new_message: str) -> str:
    try:
        response = llm.get_client().chat(
            messages=[
                {
                    "role": "user",
                    "content": _INTENT_PROMPT.format(
                        old_message=old_message[:INTENT_EXCERPT_CHARS],
                        new_message=new_message[:INTENT_EXCERPT_CHARS],
                    ),
                }
            ],
            system="只输出一个分类词，不要输出其他内容。",
            tools=[],
            model=config.LLM_FAST_MODEL,
            max_tokens=INTENT_MAX_TOKENS,
        )
        result = (response.text or "").strip().lower()
    except Exception:
        logger.warning("bot.intent_classify_failed model=%s", config.LLM_FAST_MODEL, exc_info=True)
        return FALLBACK_INTENT
    if result in INTENTS:
        return result
    return next((intent for intent in INTENTS if intent in result), FALLBACK_INTENT)


def handle_message(event: dict[str, Any]) -> None:
    incoming = _Incoming(
        request_id=f"req_{uuid.uuid4().hex[:12]}",
        chat_id=event.get("chat_id", ""),
        sender_id=event.get("sender_id", ""),
        content=event.get("content", ""),
        message_id=event.get("message_id", ""),
    )
    if incoming.sender_id != config.OWNER_OPEN_ID:
        error_log.log_error(
            incoming.request_id,
            "bot:router",
            "bot.sender_rejected",
            stderr=f"sender_id={incoming.sender_id}",
        )
        return
    if not incoming.content or _is_duplicate(incoming, event.get("event_id", "")):
        return
    with _chat_lock(incoming.chat_id), log_context.bound(request_id=incoming.request_id):
        _route(incoming)


def start_discussion(chat_id: str, content: str) -> None:
    limits = tool_limits.installed()
    if limits is None:
        logger.error("bot.discussion_unguarded chat_id=%s", chat_id)
        send_reply(chat_id, DISCUSSION_UNGUARDED_REPLY)
        return
    limits.impose(chat_id, DISCUSSION_TOOLS, purpose=DISCUSSION_PURPOSE)
    incoming = _Incoming(
        request_id=f"req_{uuid.uuid4().hex[:12]}",
        chat_id=chat_id,
        sender_id=config.OWNER_OPEN_ID,
        content=content,
        message_id="",
    )
    with _chat_lock(chat_id), log_context.bound(request_id=incoming.request_id):
        _start(incoming, content, clear_history=True)


def continue_chat(chat_id: str, content: str) -> None:
    incoming = _Incoming(
        request_id=f"req_{uuid.uuid4().hex[:12]}",
        chat_id=chat_id,
        sender_id=config.OWNER_OPEN_ID,
        content=content,
        message_id="",
    )
    with _chat_lock(chat_id), log_context.bound(request_id=incoming.request_id):
        with _tasks_lock:
            busy = chat_id in _active_tasks
        if busy:
            logger.info("bot.chat_continue_skipped chat_id=%s", chat_id)
            return
        _start(incoming, content, clear_history=False)


def _started_over(incoming: _Incoming) -> bool:
    if incoming.content.strip() not in NEW_CONVERSATION_WORDS:
        return False
    agent.history.pop(incoming.chat_id, None)
    logger.info("bot.conversation_reset chat_id=%s", incoming.chat_id)
    send_reply(incoming.chat_id, NEW_CONVERSATION_REPLY)
    return True


def _closed_discussion(incoming: _Incoming) -> bool:
    limits = tool_limits.installed()
    if limits is None:
        return False
    chat_id = incoming.chat_id
    if incoming.content.strip() in END_DISCUSSION_WORDS and limits.lift(chat_id):
        _forget_discussion(chat_id)
        logger.info("bot.discussion_ended chat_id=%s", chat_id)
        send_reply(chat_id, DISCUSSION_ENDED_REPLY)
        return True
    if not limits.close_if_idle(chat_id):
        return False
    had_plan = awaits_answer(chat_id)
    _forget_discussion(chat_id)
    logger.info("bot.discussion_lapsed chat_id=%s had_plan=%s", chat_id, had_plan)
    if had_plan:
        send_reply(chat_id, DISCUSSION_LAPSED_REPLY)
    return had_plan


def _forget_discussion(chat_id: str) -> None:
    with _tasks_lock:
        running = _active_tasks.get(chat_id)
    if running is not None:
        running.cancel_event.set()
    if awaits_answer(chat_id):
        _record_answer(chat_id, PlanAnswer.CANCELLED)
    clear_persisted_plan(chat_id)
    agent.history.pop(chat_id, None)


def _route(incoming: _Incoming) -> None:
    if incoming.content.startswith("/"):
        _handle_command(incoming)
        return
    if _closed_discussion(incoming):
        return
    if _started_over(incoming):
        return
    if _switched_persona(incoming):
        return
    if _handled_while_running(incoming):
        return
    if _plan_awaits_answer(incoming.chat_id):
        _answer_plan(incoming)
        return
    _start(incoming, incoming.content, clear_history=False)


def _is_duplicate(incoming: _Incoming, event_id: str) -> bool:
    for key in (incoming.message_id, event_id):
        if key and dedup_check(key):
            logger.info("bot.duplicate_skipped request_id=%s key=%s", incoming.request_id, key)
            return True
    return False


def _handle_command(incoming: _Incoming) -> None:
    forward = commands.handle(
        incoming.content, incoming.chat_id, incoming.request_id, sender_id=incoming.sender_id
    )
    if forward:
        handle_message(
            {
                "chat_id": forward.chat_id,
                "sender_id": forward.sender_id,
                "content": forward.content,
                "message_id": "",
            }
        )


def _switched_persona(incoming: _Incoming) -> bool:
    request = personas.parse_switch_request(incoming.content)
    if request is None:
        return False
    persona, remainder = request
    personas.switch(persona.key)
    logger.info("bot.persona_switched request_id=%s persona=%s", incoming.request_id, persona.key)
    send_reply(incoming.chat_id, PERSONA_SWITCHED_REPLY.format(name=persona.name))
    if remainder:
        handle_message(
            {
                "chat_id": incoming.chat_id,
                "sender_id": incoming.sender_id,
                "content": remainder,
                "message_id": "",
            }
        )
    return True


def _handled_while_running(incoming: _Incoming) -> bool:
    with _tasks_lock:
        active = _active_tasks.get(incoming.chat_id)
    if active is None or active.cancel_event.is_set():
        return False
    if incoming.content.strip() == active.original_message.strip():
        logger.info("bot.duplicate_content_skipped request_id=%s", incoming.request_id)
        return True
    ruled = _obvious_intent(incoming.content)
    intent = ruled or classify_intent(active.original_message, incoming.content)
    logger.info(
        "bot.intent_classified request_id=%s intent=%s source=%s old=%s",
        incoming.request_id,
        intent,
        "rule" if ruled else "llm",
        active.original_message[:TITLE_CHARS],
    )
    handler = _WHILE_RUNNING.get(intent)
    if handler is None:
        return False
    handler(incoming, active)
    return True


def _obvious_intent(content: str) -> str | None:
    if parse_confirmation(content) is Answer.CANCEL:
        return "cancel"
    return None


def with_supplements(request: str, supplements: tuple[str, ...]) -> str:
    if not supplements:
        return request
    lines = "\n".join(f"{SUPPLEMENT_MARK} {supplement}" for supplement in supplements)
    return f"{request}\n\n{lines}"


def _resume(incoming: _Incoming, active: _ChatTask) -> None:
    _start(incoming, incoming.content, clear_history=False)


def _report_running(incoming: _Incoming, active: _ChatTask) -> None:
    send_reply(
        incoming.chat_id,
        f"🔄 正在执行中: {active.original_message[:TITLE_CHARS]}\n请稍候，完成后会通知你。",
    )


def _stop(incoming: _Incoming, active: _ChatTask) -> None:
    active.cancel_event.set()
    journal = plan_journal.installed()
    if journal is not None:
        journal.task_finished(
            incoming.chat_id, outcome=TaskOutcome.CANCELLED, detail=incoming.content
        )


def _cancel(incoming: _Incoming, active: _ChatTask) -> None:
    _stop(incoming, active)
    send_reply(incoming.chat_id, f"⏹️ 已取消: {active.original_message[:TITLE_CHARS]}")


def _supplement(incoming: _Incoming, active: _ChatTask) -> None:
    _stop(incoming, active)
    send_reply(
        incoming.chat_id,
        f"📝 收到补充，重新执行:\n原始: {active.original_message[:TITLE_CHARS]}\n"
        f"补充: {incoming.content[:TITLE_CHARS]}",
    )
    supplements = (*active.supplements, incoming.content)
    _start(
        incoming,
        with_supplements(active.original_message, supplements),
        clear_history=True,
        request=active.original_message,
        supplements=supplements,
    )


def _replace(incoming: _Incoming, active: _ChatTask) -> None:
    short = CJK_SHORT_MESSAGE if CJK_PATTERN.search(incoming.content) else LATIN_SHORT_MESSAGE
    if len(incoming.content.strip()) < short:
        _report_running(incoming, active)
        return
    _stop(incoming, active)
    send_reply(
        incoming.chat_id,
        f"⏹️ 已取消旧任务: {active.original_message[:TITLE_CHARS]}\n▶️ 开始新任务",
    )
    _start(incoming, incoming.content, clear_history=False)


_WHILE_RUNNING: dict[str, Callable[[_Incoming, _ChatTask], None]] = {
    "confirm": _resume,
    "status": _report_running,
    "cancel": _cancel,
    "supplement": _supplement,
    "new_task": _replace,
}


def _plan_awaits_answer(chat_id: str) -> bool:
    return awaits_answer(chat_id)


def _answer_plan(incoming: _Incoming) -> None:
    lowered = incoming.content.strip().lower()
    answer = parse_confirmation(incoming.content)
    if is_confirmation(incoming.content):
        approve_pending(incoming.chat_id)
        _record_answer(incoming.chat_id, PlanAnswer.CONFIRMED)
        _start(incoming, incoming.content, clear_history=False)
    elif answer is Answer.CANCEL or any(keyword in lowered for keyword in _CANCEL_KEYWORDS):
        _record_answer(incoming.chat_id, PlanAnswer.CANCELLED)
        clear_persisted_plan(incoming.chat_id)
        agent.history.pop(incoming.chat_id, None)
        send_reply(incoming.chat_id, PLAN_CANCELLED_REPLY)
    else:
        _record_answer(incoming.chat_id, PlanAnswer.ADJUSTED)
        clear_persisted_plan(incoming.chat_id)
        original = _first_user_message(incoming.chat_id)
        merged = f"{original}\n\n[补充要求] {incoming.content}" if original else incoming.content
        send_reply(incoming.chat_id, PLAN_ADJUSTED_REPLY)
        _start(incoming, merged, clear_history=True)


def _record_answer(chat_id: str, answer: PlanAnswer) -> None:
    journal = plan_journal.installed()
    if journal is not None:
        journal.plan_answered(chat_id, answer)


def _first_user_message(chat_id: str) -> object:
    messages = agent.history.get(chat_id) or []
    return next(
        (message.get("content", "") for message in messages if message.get("role") == "user"), ""
    )


def _start(
    incoming: _Incoming,
    content: str,
    *,
    clear_history: bool,
    request: str | None = None,
    supplements: tuple[str, ...] = (),
) -> None:
    _run_task(
        incoming.request_id,
        incoming.chat_id,
        incoming.sender_id,
        content=content,
        message_id=incoming.message_id,
        clear_history=clear_history,
        request=request,
        supplements=supplements,
    )


def _run_task(
    request_id: str,
    chat_id: str,
    sender_id: str,
    *,
    content: str,
    message_id: str,
    clear_history: bool = True,
    request: str | None = None,
    supplements: tuple[str, ...] = (),
) -> None:
    cancel_event = threading.Event()
    task = _ChatTask(
        cancel_event=cancel_event,
        original_message=request if request is not None else content,
        request_id=request_id,
        supplements=supplements,
    )
    with _tasks_lock:
        old = _active_tasks.get(chat_id)
        if old:
            old.cancel_event.set()
        _active_tasks[chat_id] = task
    if clear_history:
        agent.history.pop(chat_id, None)
        with agent._plans_lock:
            agent._confirmed_plans.pop(chat_id, None)

    def execute() -> None:
        try:
            _process_message(
                request_id,
                chat_id,
                sender_id,
                content=content,
                message_id=message_id,
                cancel_event=cancel_event,
            )
        finally:
            with _tasks_lock:
                if _active_tasks.get(chat_id) is task:
                    del _active_tasks[chat_id]

    _task_executor.submit(execute)


def _process_message(
    request_id: str,
    chat_id: str,
    sender_id: str,
    *,
    content: str,
    message_id: str,
    cancel_event: threading.Event | None = None,
) -> None:
    with log_context.bound(request_id=request_id):
        _answer(
            request_id,
            chat_id,
            sender_id,
            content=content,
            message_id=message_id,
            cancel_event=cancel_event,
        )


def _answer(
    request_id: str,
    chat_id: str,
    sender_id: str,
    *,
    content: str,
    message_id: str,
    cancel_event: threading.Event | None,
) -> None:
    logger.info(
        "bot.message_received request_id=%s sender_id=%s content=%s",
        request_id,
        sender_id,
        content[:LOG_EXCERPT_CHARS],
    )
    try:
        reply = agent.run(
            request_id,
            chat_id,
            content,
            sender_id=sender_id,
            on_progress=callbacks.make_progress_cb(chat_id, cancel_event),
            on_plan=_plan_callback(chat_id, content=content, cancel_event=cancel_event),
            cancel_event=cancel_event,
        )
    except Exception as error:
        if _was_cancelled(cancel_event):
            logger.info("bot.cancelled_error_dropped request_id=%s error=%s", request_id, error)
            return
        error_log.log_error(request_id, "bot", "AgentError", stderr=str(error))
        failure = _failure_reply(error)
        _send_final(request_id, chat_id, _recorded(chat_id, failure, outcome=TaskOutcome.FAILED))
        return
    if _was_cancelled(cancel_event):
        logger.info("bot.cancelled_reply_dropped request_id=%s", request_id)
        return
    answer = _with_routing_hint(reply if reply and reply.strip() else EMPTY_REPLY, content)
    _send_final(request_id, chat_id, _recorded(chat_id, answer, outcome=TaskOutcome.DONE))


def _send_final(request_id: str, chat_id: str, text: str) -> None:
    sent = send_reply(chat_id, text)
    if isinstance(sent, Err):
        logger.error(
            "bot.reply_lost request_id=%s code=%s message=%s", request_id, sent.code, sent.message
        )


def _plan_callback(
    chat_id: str, *, content: str, cancel_event: threading.Event | None
) -> Callable[..., None]:
    show_plan = callbacks.make_plan_cb(chat_id, cancel_event)

    def on_plan(steps: list[str], auto_confirmed: bool = False) -> None:
        show_plan(steps, auto_confirmed)
        journal = plan_journal.installed()
        if journal is not None and not _was_cancelled(cancel_event):
            journal.plan_proposed(
                chat_id, request=content, steps=steps, auto_confirmed=auto_confirmed
            )

    return on_plan


def _recorded(chat_id: str, reply: str, *, outcome: TaskOutcome) -> str:
    journal = plan_journal.installed()
    if journal is None or not journal.has_open_plan(chat_id):
        return reply
    if not _paused(chat_id, reply):
        journal.task_finished(chat_id, outcome=outcome, detail=reply)
    url = journal.link()
    return f"{reply}\n\n{PLAN_DOC_FOOTER.format(url=url)}" if url else reply


def _paused(chat_id: str, reply: str) -> bool:
    return _plan_awaits_answer(chat_id) or any(
        marker in reply for marker in _CONFIRM_REQUEST_MARKERS
    )


def _was_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def _with_routing_hint(reply: str, content: str) -> str:
    suggested = personas.routing_suggestion(content)
    if suggested is None:
        return reply
    return f"{reply}\n\n{ROUTING_HINT.format(name=suggested.name)}"


def _failure_reply(error: Exception) -> str:
    name = type(error).__name__
    detail = str(error)[:ERROR_DETAIL_CHARS]
    if llm.is_rate_limited(error):
        return "当前请求太频繁，请稍等片刻再试。"
    if llm.is_timeout(error):
        return "请求超时了，请稍后再试。"
    if "content-blocked" in detail or "content_blocked" in detail:
        return "请求被上游服务拦截，请稍后重试。如持续出现请联系管理员。"
    return f"处理失败（{name}）：{detail}"


def shutdown() -> None:
    _executor.shutdown(wait=False)
    _task_executor.shutdown(wait=False)
