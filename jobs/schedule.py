from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from shared.errors import InvariantError
from shared.result import Err, Ok, Result

DURATION_PATTERN = re.compile(r"^(\d+)([smhd])$")
DURATION_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}
EVERY_PREFIX = "every "


@dataclass(frozen=True)
class CronSchedule:
    expression: str


@dataclass(frozen=True)
class IntervalSchedule:
    every: timedelta


type Schedule = CronSchedule | IntervalSchedule


def parse_duration(text: str) -> Result[timedelta]:
    matched = DURATION_PATTERN.fullmatch(text)
    if matched is not None:
        duration = timedelta(**{DURATION_UNITS[matched.group(2)]: int(matched.group(1))})
        if duration > timedelta(0):
            return Ok(duration)
    return Err("jobs.invalid_duration", f"时长格式应为 30s、15m、3h 或 1d，收到: {text}")


def parse_schedule(text: str) -> Result[Schedule]:
    if text.startswith(EVERY_PREFIX):
        return _parse_interval(text.removeprefix(EVERY_PREFIX).strip())
    return _parse_cron(text)


def next_fire(schedule: Schedule, *, after: datetime, timezone: str) -> datetime:
    if isinstance(schedule, IntervalSchedule):
        return after + schedule.every
    trigger = _cron_trigger(schedule.expression, ZoneInfo(timezone))
    fired = trigger.get_next_fire_time(after, after)
    if not isinstance(fired, datetime):
        raise InvariantError(f"cron {schedule.expression} never fires")
    return fired


def _cron_trigger(expression: str, zone: tzinfo) -> Any:
    cron_module = importlib.import_module("apscheduler.triggers.cron")
    return cron_module.CronTrigger.from_crontab(expression, timezone=zone)


def _parse_interval(duration_text: str) -> Result[Schedule]:
    parsed = parse_duration(duration_text)
    if isinstance(parsed, Err):
        return Err("jobs.invalid_schedule", parsed.message)
    return Ok(IntervalSchedule(parsed.value))


def _parse_cron(expression: str) -> Result[Schedule]:
    try:
        _cron_trigger(expression, UTC)
    except ValueError as error:
        return Err("jobs.invalid_schedule", f"cron 表达式无效: {expression}（{error}）")
    return Ok(CronSchedule(expression))
