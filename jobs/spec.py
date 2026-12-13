from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import time, timedelta
from types import NoneType
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError
from ruamel.yaml.scalarstring import LiteralScalarString

from jobs.change import JobEdit
from jobs.schedule import Schedule, parse_duration, parse_schedule
from shared.result import Err, Ok, Result

DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_DIGEST_AT = time(9, 0)
DEFAULT_TIMEOUT = timedelta(minutes=30)
DEFAULT_REPEAT_EVERY = 6
JOB_ID_PATTERN = r"^[a-z0-9-]+$"
DEFAULT_PERSONA = "assistant"
DEFAULT_MAX_ROUNDS = 15
MAX_ROUNDS_LIMIT = 40
PERSONA_PATTERN = r"^[a-z_]+$"
NO_UPDATE = "NO_UPDATE"
COMMAND_ONLY_FIELDS = ("command", "shell", "cwd", "env_file", "env")
AGENT_ONLY_FIELDS = ("prompt", "persona", "allow_write", "write_targets", "allow_web", "max_rounds")
APPEND_GRANTS = frozenset({"append_doc", "append_sheet_rows"})
VALUE_ERROR_PREFIX = "Value error, "

MAX_JOB_YAML_CHARS = 4000
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs"})
VISIBLE_CONTROLS = frozenset({"\n", "\t"})


DOC_KINDS = frozenset({"docx", "wiki"})
SHEET_KINDS = frozenset({"sheets"})
BARE_TOKEN = re.compile(r"[A-Za-z0-9]{10,}")
TARGET_URL = re.compile(
    r"https://[A-Za-z0-9.-]+/(?P<kind>docx|wiki|sheets)/(?P<token>[A-Za-z0-9]{10,})/?"
    r"(?:\?[^/#]*)?(?:#[^/]*)?"
)


@dataclass(frozen=True)
class Target:
    kind: str | None
    token: str


def parse_target(value: object) -> Target | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    bare = BARE_TOKEN.fullmatch(text)
    if bare:
        return Target(kind=None, token=bare.group(0))
    found = TARGET_URL.fullmatch(text)
    if not found:
        return None
    return Target(kind=found.group("kind"), token=found.group("token"))


class NotifySpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    on_failure: bool = True
    on_recovery: bool = True
    on_success: bool = False
    repeat_every: int = Field(default=DEFAULT_REPEAT_EVERY, ge=1)
    on_result: Literal["always", "changed", "never"] = "always"


class JobSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=JOB_ID_PATTERN)
    name: str
    type: Literal["command", "agent"]
    schedule: Schedule
    command: tuple[str, ...] | None = None
    shell: str | None = None
    cwd: str | None = None
    env_file: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    timeout: timedelta = DEFAULT_TIMEOUT
    expect_success_within: timedelta | None = None
    prompt: str | None = Field(default=None, min_length=1)
    persona: str = Field(default=DEFAULT_PERSONA, pattern=PERSONA_PATTERN)
    allow_write: tuple[Literal["create_doc", "append_doc", "append_sheet_rows"], ...] = ()
    write_targets: tuple[str, ...] = ()
    allow_web: bool = False
    max_rounds: int = Field(default=DEFAULT_MAX_ROUNDS, ge=1, le=MAX_ROUNDS_LIMIT)
    notify: NotifySpec = NotifySpec()
    enabled: bool = True

    @property
    def is_agent(self) -> bool:
        return self.type == "agent"

    @field_validator("schedule", mode="before")
    @classmethod
    def parse_schedule_field(cls, raw_schedule: Any) -> Any:
        if isinstance(raw_schedule, dict) and set(raw_schedule) == {"every"}:
            raw_schedule = f"every {raw_schedule['every']}"
        if not isinstance(raw_schedule, str):
            return raw_schedule
        parsed = parse_schedule(raw_schedule)
        if isinstance(parsed, Err):
            raise ValueError(parsed.message)
        return parsed.value

    @field_validator("timeout", "expect_success_within", mode="before")
    @classmethod
    def parse_duration_field(cls, raw_duration: Any) -> Any:
        if not isinstance(raw_duration, str):
            return raw_duration
        parsed = parse_duration(raw_duration)
        if isinstance(parsed, Err):
            raise ValueError(parsed.message)
        return parsed.value

    @model_validator(mode="after")
    def require_fields_of_its_type(self) -> JobSpec:
        if self.is_agent:
            _require_agent_fields(self)
        else:
            _require_command_fields(self)
        return self


def _require_agent_fields(job: JobSpec) -> None:
    misplaced = [name for name in COMMAND_ONLY_FIELDS if name in job.model_fields_set]
    if misplaced:
        raise ValueError(f"agent 任务不能写 {'、'.join(misplaced)}")
    if job.prompt is None:
        raise ValueError("agent 任务必须写 prompt")
    if job.notify.on_success:
        raise ValueError("agent 任务用 notify.on_result 控制结果通知，不能写 on_success")
    unreadable = [target for target in job.write_targets if parse_target(target) is None]
    if unreadable:
        raise ValueError(
            f"write_targets 看不懂：{'、'.join(unreadable)}。"
            "写文档或表格的完整链接（/docx/、/wiki/、/sheets/ 后面跟 token），或者直接写 token"
        )
    appends = APPEND_GRANTS.intersection(job.allow_write)
    if appends and not job.write_targets:
        raise ValueError(
            f"allow_write 有 {'、'.join(sorted(appends))} 时"
            "要在 write_targets 里写明追加到哪些文档或表格"
        )
    if job.write_targets and not appends:
        raise ValueError("write_targets 只在 allow_write 有 append_doc 或 append_sheet_rows 时使用")


def _require_command_fields(job: JobSpec) -> None:
    misplaced = [name for name in AGENT_ONLY_FIELDS if name in job.model_fields_set]
    if "on_result" in job.notify.model_fields_set:
        misplaced.append("notify.on_result")
    if misplaced:
        raise ValueError(f"命令任务不能写 {'、'.join(misplaced)}")
    if (job.command is None) == (job.shell is None):
        raise ValueError("command 和 shell 必须且只能写一个")


class JobsFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    timezone: str = DEFAULT_TIMEZONE
    digest_at: time = DEFAULT_DIGEST_AT
    jobs: tuple[JobSpec, ...] = ()

    @field_validator("timezone")
    @classmethod
    def require_known_timezone(cls, timezone: str) -> str:
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"未知时区: {timezone}") from error
        return timezone

    @model_validator(mode="after")
    def require_unique_job_ids(self) -> JobsFile:
        seen: set[str] = set()
        for job in self.jobs:
            if job.id in seen:
                raise ValueError(f"任务 id 重复: {job.id}")
            seen.add(job.id)
        return self


@dataclass(frozen=True)
class InvalidJobsFile(Err):
    kept_previous: bool = False


@dataclass(frozen=True)
class EditPreview:
    edit: JobEdit
    job: JobSpec
    previous: JobSpec | None


def canonical_job_yaml(job_yaml: str) -> Result[str]:
    entry = _plain_entry(job_yaml)
    if isinstance(entry, Err):
        return entry
    text = _dump_entry(entry.value)
    if len(text) > MAX_JOB_YAML_CHARS:
        return _too_long()
    return Ok(text)


def parse_job_entry(job_yaml: str) -> Result[JobSpec]:
    entry = _plain_entry(job_yaml)
    if isinstance(entry, Err):
        return entry
    try:
        return Ok(JobSpec.model_validate(entry.value))
    except ValidationError as error:
        return Err("jobs.invalid_spec", _describe_validation_error(error))


def _plain_entry(job_yaml: str) -> Result[dict[str, Any]]:
    if len(job_yaml) > MAX_JOB_YAML_CHARS:
        return _too_long()
    try:
        document = YAML(typ="safe").load(job_yaml)
    except MarkedYAMLError as error:
        line = error.problem_mark.line + 1 if error.problem_mark else 0
        return Err("jobs.invalid_yaml", f"YAML 语法错误，第 {line} 行: {error.problem}")
    if isinstance(document, list) and len(document) == 1:
        document = document[0]
    if not isinstance(document, dict):
        return Err(
            "jobs.not_a_job", "job_yaml 要是一个任务的 YAML 映射（id、name、schedule 等字段）"
        )
    return _plain_problem(document) or Ok(document)


def _plain_problem(value: object) -> Err | None:
    if isinstance(value, dict):
        for key, item in value.items():
            problem = _plain_problem(item) if isinstance(key, str) else _not_plain()
            problem = problem or _plain_problem(key)
            if problem:
                return problem
        return None
    if isinstance(value, list):
        return next(filter(None, map(_plain_problem, value)), None)
    if isinstance(value, str):
        hidden = any(
            unicodedata.category(char) in HIDDEN_CATEGORIES and char not in VISIBLE_CONTROLS
            for char in value
        )
        return (
            Err("jobs.hidden_characters", "任务里不能有看不见的控制字符或格式字符")
            if hidden
            else None
        )
    return None if isinstance(value, bool | int | float | NoneType) else _not_plain()


def _dump_entry(entry: dict[str, Any]) -> str:
    yaml = YAML(typ="rt")
    yaml.width = MAX_JOB_YAML_CHARS
    yaml.indent(mapping=2, sequence=4, offset=2)
    buffer = io.StringIO()
    yaml.dump(_literal_blocks(entry), buffer)
    return buffer.getvalue()


def _literal_blocks(value: object) -> object:
    if isinstance(value, str) and "\n" in value:
        return LiteralScalarString(value)
    if isinstance(value, dict):
        return {key: _literal_blocks(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_literal_blocks(item) for item in value]
    return value


def _not_plain() -> Err:
    return Err(
        "jobs.not_plain_yaml",
        "任务里只能有普通的文字、数字、列表和映射，不支持 !!binary 之类的标签、日期和非文字的键",
    )


def _too_long() -> Err:
    return Err("jobs.entry_too_long", f"一个任务的 YAML 不能超过 {MAX_JOB_YAML_CHARS} 个字符")


def parse_jobs_file(text: str) -> Result[JobsFile]:
    try:
        document = YAML(typ="safe").load(text)
    except MarkedYAMLError as error:
        line = error.problem_mark.line + 1 if error.problem_mark else 0
        return Err("jobs.invalid_yaml", f"YAML 语法错误，第 {line} 行: {error.problem}")
    try:
        return Ok(JobsFile.model_validate({} if document is None else document))
    except ValidationError as error:
        return Err("jobs.invalid_spec", _describe_validation_error(error))


def _describe_validation_error(error: ValidationError) -> str:
    return "; ".join(
        f"{_field_path(issue['loc'])}: {issue['msg'].removeprefix(VALUE_ERROR_PREFIX)}"
        for issue in error.errors()
    )


def _field_path(location: tuple[int | str, ...]) -> str:
    path = ""
    for part in location:
        path += f"[{part}]" if isinstance(part, int) else f".{part}" if path else str(part)
    return path or "(root)"
