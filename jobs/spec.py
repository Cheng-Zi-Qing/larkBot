from __future__ import annotations

from dataclasses import dataclass
from datetime import time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError

from jobs.schedule import Schedule, parse_duration, parse_schedule
from shared.result import Err, Ok, Result

DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_DIGEST_AT = time(9, 0)
DEFAULT_TIMEOUT = timedelta(minutes=30)
DEFAULT_REPEAT_EVERY = 6
JOB_ID_PATTERN = r"^[a-z0-9-]+$"
AGENT_NOT_SUPPORTED = "agent 任务还没支持"
VALUE_ERROR_PREFIX = "Value error, "


class NotifySpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    on_failure: bool = True
    on_recovery: bool = True
    on_success: bool = False
    repeat_every: int = Field(default=DEFAULT_REPEAT_EVERY, ge=1)


class JobSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=JOB_ID_PATTERN)
    name: str
    type: Literal["command"]
    schedule: Schedule
    command: tuple[str, ...] | None = None
    shell: str | None = None
    cwd: str | None = None
    env_file: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    timeout: timedelta = DEFAULT_TIMEOUT
    expect_success_within: timedelta | None = None
    notify: NotifySpec = NotifySpec()
    enabled: bool = True

    @field_validator("type", mode="before")
    @classmethod
    def reject_agent_type(cls, job_type: Any) -> Any:
        if job_type == "agent":
            raise ValueError(AGENT_NOT_SUPPORTED)
        return job_type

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
    def require_exactly_one_command_form(self) -> JobSpec:
        if (self.command is None) == (self.shell is None):
            raise ValueError("command 和 shell 必须且只能写一个")
        return self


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
