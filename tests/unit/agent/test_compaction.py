from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

import config
from agent import compaction
from llm import LLMResponse


class SummaryClient:
    def __init__(self, text: str | None = "摘要", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.requests: list[dict[str, Any]] = []

    def chat(self, **request: Any) -> LLMResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return LLMResponse(text=self.text, tool_calls=[], stop_reason="end_turn", raw=None)


CONVERSATION: list[dict[str, Any]] = [
    {"role": "user", "content": "读一下周报"},
    {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "我去读"},
            SimpleNamespace(type="tool_use", id="t1", name="read_doc", input={"doc": "D1"}),
        ],
    },
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "A"}]},
    {"role": "assistant", "content": [{"type": "text", "text": "要点是 A"}]},
]


def test_the_transcript_keeps_words_calls_and_results() -> None:
    assert compaction.transcript(CONVERSATION) == (
        "用户：读一下周报\n"
        '助手：我去读 [调用 read_doc {"doc": "D1"}]\n'
        "用户：[结果 A]\n"
        "助手：要点是 A"
    )


def test_long_tool_inputs_and_results_are_cut() -> None:
    long = "x" * 1000
    messages = [
        {"role": "assistant", "content": [{"type": "tool_use", "name": "w", "input": {"t": long}}]},
        {"role": "user", "content": [{"type": "tool_result", "content": long}]},
    ]

    first, second = compaction.transcript(messages).split("\n")

    assert len(first) == len("助手：[调用 w ") + compaction.TOOL_INPUT_CHARS + len("]")
    assert second == f"用户：[结果 {'x' * compaction.TOOL_RESULT_CHARS}]"


def test_a_summary_comes_from_the_fast_model_without_tools() -> None:
    client = SummaryClient(text="  读过周报，要点是 A  ")
    with patch("agent.compaction.llm.get_client", return_value=client):
        summary = compaction.summarize(CONVERSATION)

    assert summary == "读过周报，要点是 A"
    [request] = client.requests
    assert request["model"] == config.LLM_FAST_MODEL
    assert request["tools"] == []
    assert request["system"] == compaction.SUMMARY_SYSTEM
    assert request["messages"] == [{"role": "user", "content": compaction.transcript(CONVERSATION)}]


def test_a_failed_or_empty_summary_gives_nothing() -> None:
    for client in (SummaryClient(error=RuntimeError("down")), SummaryClient(text="  ")):
        with patch("agent.compaction.llm.get_client", return_value=client):
            assert compaction.summarize(CONVERSATION) is None


def test_the_summary_request_is_capped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = SummaryClient(text="摘要")
    with (
        patch("agent.compaction.llm.get_client", return_value=client),
        caplog.at_level(logging.INFO, logger="agent.compaction"),
    ):
        compaction.summarize(CONVERSATION)

    assert client.requests[0]["max_tokens"] == compaction.SUMMARY_TOKENS
    assert caplog.messages == ["agent.compacted messages=4 summary_chars=2"]


def test_a_failed_summary_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = SummaryClient(error=RuntimeError("down"))
    with (
        patch("agent.compaction.llm.get_client", return_value=client),
        caplog.at_level(logging.INFO, logger="agent.compaction"),
    ):
        compaction.summarize(CONVERSATION)

    assert caplog.messages == ["agent.compaction_failed messages=4"]


def test_a_reply_without_text_gives_nothing() -> None:
    with patch("agent.compaction.llm.get_client", return_value=SummaryClient(text=None)):
        assert compaction.summarize(CONVERSATION) is None


def test_odd_messages_and_blocks_read_as_little_as_possible() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": None},
        {
            "role": "assistant",
            "content": [
                {"type": "text"},
                {"type": "image"},
                SimpleNamespace(type="text"),
                {"type": "tool_use", "name": "写文档", "input": {"标题": "周报"}},
            ],
        },
        {"role": "user", "content": [{"type": "tool_result"}]},
    ]

    assert compaction.transcript(messages) == (
        'system：\n助手：[调用 写文档 {"标题": "周报"}]\n用户：[结果 ]'
    )


def test_a_very_long_transcript_keeps_its_end() -> None:
    messages = [{"role": "user", "content": "x" * compaction.TRANSCRIPT_CHARS}]
    messages.append({"role": "assistant", "content": "最后"})

    text = compaction.transcript(messages)

    assert len(text) == compaction.TRANSCRIPT_CHARS
    assert text.endswith("\n助手：最后")
