from __future__ import annotations

import re
import string
from enum import StrEnum

STRICT_CONFIRM_WORDS = frozenset({"确认", "确定"})
CONFIRM_WORDS = STRICT_CONFIRM_WORDS | {
    "好",
    "好的",
    "是",
    "是的",
    "可以",
    "ok",
    "yes",
    "执行",
    "执行吧",
    "继续",
    "继续吧",
    "开始",
    "开始吧",
    "确认执行",
    "go",
}
CANCEL_WORDS = frozenset(
    {"取消", "算了", "不要", "不要了", "不用", "不用了", "别", "不", "先不", "no", "cancel"}
)
NEGATIONS = ("别", "不", "没", "先不", "不要", "取消", "算了")
TRIMMED = string.whitespace + string.punctuation + "。，、；：！？…\uff5e\u3000"
CLAUSE_BREAK = re.compile(r"[\s,.;:!?，。、；：！？…\uff5e]+")


class Answer(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"
    OTHER = "other"


def parse_confirmation(text: str, *, strict: bool = False) -> Answer:
    normalized = text.strip(TRIMMED).lower()
    if normalized in CANCEL_WORDS:
        return Answer.CANCEL
    if any(negation in normalized for negation in NEGATIONS):
        return Answer.OTHER
    if normalized in (STRICT_CONFIRM_WORDS if strict else CONFIRM_WORDS):
        return Answer.CONFIRM
    return Answer.OTHER


def is_confirmation(text: str) -> bool:
    clauses = [clause for clause in CLAUSE_BREAK.split(text) if clause]
    return bool(clauses) and all(parse_confirmation(clause) is Answer.CONFIRM for clause in clauses)
