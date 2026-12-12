from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from shared.confirmation import (
    CONFIRM_WORDS,
    NEGATIONS,
    TRIMMED,
    Answer,
    is_confirmation,
    parse_confirmation,
)


@pytest.mark.parametrize("text", ["确认", "好的。", "  OK ", "yes!", "是的", "可以！", "好"])
def test_a_bare_confirmation_word_confirms(text: str) -> None:
    assert parse_confirmation(text) is Answer.CONFIRM


@pytest.mark.parametrize("text", ["取消", "算了", "不要了。", "别", "不用了", "cancel"])
def test_a_bare_cancel_word_cancels(text: str) -> None:
    assert parse_confirmation(text) is Answer.CANCEL


@pytest.mark.parametrize(
    "text",
    [
        "先别删",
        "不确认",
        "确认一下这个任务是干嘛的",
        "好的，不过先看看日志",
        "",
        "   ",
        "hello 是什么任务",
    ],
)
def test_anything_else_is_neither(text: str) -> None:
    assert parse_confirmation(text) is Answer.OTHER


@given(
    st.text(max_size=8),
    st.sampled_from(NEGATIONS),
    st.text(max_size=8),
)
def test_a_message_with_a_negation_never_confirms(before: str, negation: str, after: str) -> None:
    assert parse_confirmation(f"{before}{negation}{after}") is not Answer.CONFIRM


@given(st.text(max_size=12))
def test_a_confirmation_is_one_confirmation_word_and_trimmed_marks(text: str) -> None:
    if parse_confirmation(text) is Answer.CONFIRM:
        assert text.strip(TRIMMED).lower() in CONFIRM_WORDS


@given(st.sampled_from(sorted(CONFIRM_WORDS)), st.text(alphabet="。！? \n", max_size=3))
def test_trailing_punctuation_does_not_stop_a_confirmation(word: str, marks: str) -> None:
    assert parse_confirmation(f"{word}{marks}") is Answer.CONFIRM


@pytest.mark.parametrize("text", ["确认", "确定。", " 确认！"])
def test_a_strict_confirmation_takes_only_confirm_words(text: str) -> None:
    assert parse_confirmation(text, strict=True) is Answer.CONFIRM


@pytest.mark.parametrize("text", ["好", "好的", "可以", "ok", "是的"])
def test_a_strict_confirmation_ignores_casual_agreement(text: str) -> None:
    assert parse_confirmation(text, strict=True) is Answer.OTHER
    assert parse_confirmation(text) is Answer.CONFIRM


def test_cancel_words_cancel_in_strict_mode_too() -> None:
    assert parse_confirmation("算了", strict=True) is Answer.CANCEL


@pytest.mark.parametrize("text", ["好的，执行吧", "确认。开始", "ok go", "执行", "继续吧！"])
def test_a_reply_of_only_confirmation_words_is_a_confirmation(text: str) -> None:
    assert is_confirmation(text)


@pytest.mark.parametrize(
    "text",
    ["先别执行", "好的，不过先看看日志", "执行，但是别删", "没问题", "", "，。", "执行一下这个吗"],
)
def test_a_reply_with_anything_else_is_not_a_confirmation(text: str) -> None:
    assert not is_confirmation(text)


@given(
    st.text(max_size=8),
    st.sampled_from(NEGATIONS),
    st.text(max_size=8),
)
def test_a_reply_with_a_negation_is_never_a_confirmation(
    before: str, negation: str, after: str
) -> None:
    assert not is_confirmation(f"{before}{negation}{after}")


@given(st.lists(st.sampled_from(sorted(CONFIRM_WORDS)), min_size=1, max_size=3))
def test_confirmation_words_joined_by_commas_confirm(words: list[str]) -> None:
    assert is_confirmation("，".join(words))
