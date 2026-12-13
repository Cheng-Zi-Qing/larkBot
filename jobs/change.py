from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ChangeKind(StrEnum):
    DELETE = "delete"
    PAUSE = "pause"
    RESUME = "resume"
    RUN = "run"


class EditKind(StrEnum):
    ADD = "add"
    MODIFY = "modify"


class View(StrEnum):
    LIST = "list"
    DETAIL = "detail"


class Decision(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"


CHANGE_VERBS: dict[ChangeKind, str] = {
    ChangeKind.DELETE: "删除",
    ChangeKind.PAUSE: "暂停",
    ChangeKind.RESUME: "恢复",
    ChangeKind.RUN: "立即运行",
}
EDIT_VERBS: dict[EditKind, str] = {EditKind.ADD: "新增", EditKind.MODIFY: "修改"}
OPERATION_KEY = "op"
JOB_ID_KEY = "job_id"
PROPOSAL_ID_KEY = "proposal_id"
VIEW_KEY = "view"


@dataclass(frozen=True)
class JobChange:
    kind: ChangeKind
    job_id: str

    @property
    def verb(self) -> str:
        return CHANGE_VERBS[self.kind]


@dataclass(frozen=True)
class JobEdit:
    kind: EditKind
    job_id: str
    job_yaml: str

    @property
    def verb(self) -> str:
        return EDIT_VERBS[self.kind]


@dataclass(frozen=True)
class AppliedChange:
    change: JobChange | JobEdit
    job_name: str
    summary: str
    removed_yaml: str | None = None
    previous_yaml: str | None = None


def change_value(change: JobChange, *, view: View) -> dict[str, str]:
    return {OPERATION_KEY: change.kind.value, JOB_ID_KEY: change.job_id, VIEW_KEY: view.value}


def decision_value(decision: Decision, proposal_id: str) -> dict[str, str]:
    return {OPERATION_KEY: decision.value, PROPOSAL_ID_KEY: proposal_id}
