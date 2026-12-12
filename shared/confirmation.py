from __future__ import annotations

import string
from enum import StrEnum

CONFIRM_WORDS = frozenset({"确认", "确定", "好", "好的", "是", "是的", "可以", "ok", "yes"})
CANCEL_WORDS = frozenset(
    {"取消", "算了", "不要", "不要了", "不用", "不用了", "别", "不", "先不", "no", "cancel"}
)
NEGATIONS = ("别", "不", "没", "先不", "不要", "取消", "算了")
TRIMMED = string.whitespace + string.punctuation + "。，、；：！？…\uff5e\u3000"


class Answer(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"
    OTHER = "other"


def parse_confirmation(text: str) -> Answer:
    normalized = text.strip(TRIMMED).lower()
    if normalized in CANCEL_WORDS:
        return Answer.CANCEL
    if any(negation in normalized for negation in NEGATIONS):
        return Answer.OTHER
    if normalized in CONFIRM_WORDS:
        return Answer.CONFIRM
    return Answer.OTHER
