from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent.conversation import (
    SUMMARY_ACK,
    SUMMARY_HEADING,
    compacted,
    estimated_tokens,
    resumable,
)

Message = dict[str, Any]


def ask(text: str) -> Message:
    return {"role": "user", "content": text}


def say(text: str) -> Message:
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def call(tool_id: str) -> Message:
    return {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": tool_id, "name": "read_doc", "input": {}}],
    }


def sdk_call(tool_id: str) -> Message:
    block = SimpleNamespace(type="tool_use", id=tool_id, name="read_doc", input={})
    return {"role": "assistant", "content": [block]}


def result(tool_id: str) -> Message:
    return {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}],
    }


def test_a_finished_conversation_is_kept_whole() -> None:
    messages = [ask("读一下文档"), call("t1"), result("t1"), say("读完了"), ask("总结一下")]

    assert resumable(messages, max_messages=10) == messages


@pytest.mark.parametrize("pending", [call("t2"), sdk_call("t2")])
def test_a_call_left_unanswered_by_a_pause_is_dropped(pending: Message) -> None:
    messages = [ask("改文档"), call("t1"), result("t1"), pending]

    assert resumable(messages, max_messages=10) == messages[:3]


def test_a_long_conversation_restarts_at_a_question_not_inside_a_tool_round() -> None:
    messages = [ask("一"), call("t1"), result("t1"), say("好"), ask("二"), say("好")]

    assert resumable(messages, max_messages=4) == [ask("二"), say("好")]
    assert resumable(messages, max_messages=6) == messages


def test_a_conversation_cut_inside_a_tool_round_resumes_at_the_next_question() -> None:
    messages = [result("t0"), say("好"), ask("二"), say("好")]

    assert resumable(messages, max_messages=10) == [ask("二"), say("好")]


def test_a_conversation_with_no_question_left_starts_over() -> None:
    assert resumable([result("t0"), say("好")], max_messages=10) == []


def test_the_input_is_not_changed() -> None:
    messages = [ask("改文档"), call("t1")]

    resumable(messages, max_messages=10)

    assert messages == [ask("改文档"), call("t1")]


turns = st.lists(st.sampled_from(["ask", "say", "round"]), max_size=30).map(
    lambda kinds: [
        message
        for index, kind in enumerate(kinds)
        for message in (
            [call(f"t{index}"), result(f"t{index}")]
            if kind == "round"
            else [ask(f"q{index}") if kind == "ask" else say(f"a{index}")]
        )
    ]
)


@given(turns, st.booleans(), st.integers(min_value=1, max_value=40))
def test_what_is_kept_is_a_well_formed_tail(
    messages: list[Message], paused: bool, max_messages: int
) -> None:
    history = [*messages, call("pending")] if paused else messages

    kept = resumable(history, max_messages=max_messages)

    end = len(history) - (1 if paused else 0)
    assert len(kept) <= max_messages
    assert kept == history[end - len(kept) : end]
    if kept:
        assert kept[0]["role"] == "user"
        assert isinstance(kept[0]["content"], str)
    calls = [m for m in kept if m["role"] == "assistant" and m["content"][0]["type"] == "tool_use"]
    for message in calls:
        follower = kept[kept.index(message) + 1]
        assert follower["content"][0]["tool_use_id"] == message["content"][0]["id"]


def test_a_short_conversation_is_not_compacted() -> None:
    messages = [ask("一"), say("好"), call("t1")]
    summaries: list[list[Message]] = []

    kept = compacted(
        messages,
        compact_at_tokens=estimated_tokens(messages),
        keep_tokens=1,
        summarize=summaries.append,
    )

    assert kept == messages[:2]
    assert summaries == []


def test_a_long_conversation_keeps_the_recent_turns_and_a_summary_of_the_rest() -> None:
    old = [ask("读周报"), call("t1"), result("t1"), say("要点是 A")]
    recent = [ask("改标题"), say("改好了")]
    seen: list[list[Message]] = []

    def summarize(messages: list[Message]) -> str:
        seen.append(messages)
        return "读过周报，要点是 A"

    kept = compacted(
        [*old, *recent],
        compact_at_tokens=estimated_tokens([*old, *recent]) - 1,
        keep_tokens=estimated_tokens(recent),
        summarize=summarize,
    )

    assert seen == [old]
    assert kept == [
        {"role": "user", "content": f"{SUMMARY_HEADING}\n读过周报，要点是 A"},
        {"role": "assistant", "content": SUMMARY_ACK},
        *recent,
    ]


def test_without_a_summary_the_old_turns_are_dropped() -> None:
    old = [ask("读周报"), say("要点是 A")]
    recent = [ask("改标题"), say("改好了")]

    kept = compacted(
        [*old, *recent],
        compact_at_tokens=1,
        keep_tokens=estimated_tokens(recent),
        summarize=lambda _: None,
    )

    assert kept == recent


def test_one_long_tool_turn_is_kept_from_its_question() -> None:
    turn = [ask("整理文档"), call("t1"), result("t1"), call("t2"), result("t2"), say("好")]
    seen: list[list[Message]] = []

    def summarize(messages: list[Message]) -> str:
        seen.append(messages)
        return "打过招呼"

    kept = compacted(
        [ask("早"), say("早"), *turn],
        compact_at_tokens=1,
        keep_tokens=estimated_tokens(turn[-2:]),
        summarize=summarize,
    )

    assert seen == [[ask("早"), say("早")]]
    assert kept[2:] == turn


@given(turns, st.integers(min_value=0, max_value=400), st.integers(min_value=0, max_value=400))
def test_a_compacted_conversation_is_well_formed(
    messages: list[Message], compact_at: int, keep: int
) -> None:
    kept = compacted(
        messages, compact_at_tokens=compact_at, keep_tokens=keep, summarize=lambda _: "摘要"
    )

    if kept:
        assert kept[0]["role"] == "user"
        assert isinstance(kept[0]["content"], str)
    body = kept[2:] if kept and kept[0]["content"].startswith(SUMMARY_HEADING) else kept
    assert body == messages[len(messages) - len(body) :]
    for index, message in enumerate(body):
        if message["role"] == "assistant" and message["content"][0]["type"] == "tool_use":
            assert body[index + 1]["content"][0]["tool_use_id"] == message["content"][0]["id"]


def test_a_message_is_counted_by_its_size() -> None:
    short, long = ask("一"), ask("一" * 200)

    assert 0 < estimated_tokens([short]) < estimated_tokens([long])
    assert estimated_tokens([short, long]) == estimated_tokens([short]) + estimated_tokens([long])
    assert estimated_tokens([]) == 0


def test_a_conversation_under_the_budget_keeps_every_turn() -> None:
    messages = [ask(str(index)) for index in range(300)]

    kept = compacted(
        messages,
        compact_at_tokens=estimated_tokens(messages),
        keep_tokens=1,
        summarize=lambda _: "摘要",
    )

    assert kept == messages
