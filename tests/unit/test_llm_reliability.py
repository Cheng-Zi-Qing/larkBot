from __future__ import annotations

from typing import Any

import anthropic
import httpx2
import openai
import pytest

import config
import llm

REQUEST = httpx2.Request("POST", "https://api.test")


def status_error(error_type: type[Any], status: int) -> Exception:
    response = httpx2.Response(status, request=REQUEST)
    error: Exception = error_type("failed", response=response, body=None)
    return error


@pytest.mark.parametrize(
    "error", [status_error(anthropic.RateLimitError, 429), status_error(openai.RateLimitError, 429)]
)
def test_sdk_rate_limits_are_recognised(error: Exception) -> None:
    assert llm.is_rate_limited(error)
    assert not llm.is_bad_request(error)


@pytest.mark.parametrize(
    "error",
    [status_error(anthropic.BadRequestError, 400), status_error(openai.BadRequestError, 400)],
)
def test_sdk_bad_requests_are_recognised(error: Exception) -> None:
    assert llm.is_bad_request(error)
    assert not llm.is_rate_limited(error)


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APITimeoutError(request=REQUEST),
        openai.APITimeoutError(request=REQUEST),
    ],
)
def test_sdk_timeouts_are_recognised(error: Exception) -> None:
    assert llm.is_timeout(error)


@pytest.mark.parametrize(
    "error", [RuntimeError("rate limited"), ValueError("429"), type("BadThing", (Exception,), {})()]
)
def test_errors_are_not_classified_by_name_or_text(error: Exception) -> None:
    assert not llm.is_rate_limited(error)
    assert not llm.is_bad_request(error)
    assert not llm.is_timeout(error)


def test_only_a_rate_limit_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("llm.time.sleep", lambda _: None)
    attempts: list[int] = []

    def flaky() -> str:
        attempts.append(1)
        if len(attempts) == 1:
            raise status_error(anthropic.RateLimitError, 429)
        return "ok"

    def mentions_429() -> str:
        raise ValueError("429 in the text is not a rate limit")

    assert llm._retry_on_rate_limit(flaky)() == "ok"
    assert len(attempts) == 2
    with pytest.raises(ValueError, match="not a rate limit"):
        llm._retry_on_rate_limit(mentions_429)()


TOOLS = [{"name": "a", "input_schema": {}}, {"name": "b", "input_schema": {}}]


def test_claude_requests_cache_the_system_prompt_and_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config, "LLM_PROMPT_CACHE", True)

    system, tools = llm.cached_request_parts("你是助手", TOOLS, model="claude-sonnet-5-5")

    assert system == [{"type": "text", "text": "你是助手", "cache_control": {"type": "ephemeral"}}]
    assert tools[-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in tools[0]
    assert "cache_control" not in TOOLS[-1]


@pytest.mark.parametrize(
    ("enabled", "model"), [(False, "claude-sonnet-5-5"), (True, "glm-4"), (True, "gpt-4o")]
)
def test_requests_are_unchanged_when_caching_does_not_apply(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, model: str
) -> None:
    monkeypatch.setattr(config, "LLM_PROMPT_CACHE", enabled)

    assert llm.cached_request_parts("你是助手", TOOLS, model=model) == ("你是助手", TOOLS)


def test_an_empty_system_prompt_and_no_tools_stay_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "LLM_PROMPT_CACHE", True)

    assert llm.cached_request_parts("", [], model="claude-sonnet-5-5") == ("", [])


UNREACHABLE = "http://127.0.0.1:9"
PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


@pytest.fixture
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.usefixtures("no_proxy")
def test_the_anthropic_client_reaches_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "ANTHROPIC_BASE_URL", UNREACHABLE)
    client = llm.AnthropicClient()

    with pytest.raises(anthropic.APIError):
        client._client.with_options(max_retries=0).messages.create(
            model="claude-haiku-5-5", max_tokens=1, messages=[{"role": "user", "content": "hi"}]
        )


@pytest.mark.usefixtures("no_proxy")
def test_the_openai_client_reaches_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", UNREACHABLE)
    client = llm.OpenAIClient()

    with pytest.raises(openai.APIError):
        client._client.with_options(max_retries=0).chat.completions.create(
            model="gpt-4o", messages=[{"role": "user", "content": "hi"}]
        )
