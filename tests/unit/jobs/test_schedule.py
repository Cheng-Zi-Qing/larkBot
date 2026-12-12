from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.schedule import (
    CronSchedule,
    IntervalSchedule,
    next_fire,
    parse_duration,
    parse_schedule,
)
from shared.result import Err, Ok

SHANGHAI = "Asia/Shanghai"
NOON_UTC = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

moments = st.integers(min_value=0, max_value=15 * 365 * 24 * 3600).map(
    lambda seconds: datetime(2020, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
)
cron_expressions = st.sampled_from(
    ["* * * * *", "0 * * * *", "*/7 * * * *", "30 8 * * 1-5", "0 0 1 * *", "15 3,15 * * *"]
)
intervals = st.timedeltas(min_value=timedelta(seconds=1), max_value=timedelta(days=3))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30s", timedelta(seconds=30)),
        ("15m", timedelta(minutes=15)),
        ("3h", timedelta(hours=3)),
        ("1d", timedelta(days=1)),
    ],
)
def test_parse_duration_accepts_each_unit(text: str, expected: timedelta) -> None:
    assert parse_duration(text) == Ok(expected)


@pytest.mark.parametrize("text", ["", "15", "m", "0m", "-5m", "1.5h", "5 minutes", "15M"])
def test_parse_duration_rejects_malformed_text(text: str) -> None:
    assert isinstance(parse_duration(text), Err)


def test_parse_duration_error_has_a_stable_code() -> None:
    assert parse_duration("soon") == Err(
        "jobs.invalid_duration", "时长格式应为 30s、15m、3h 或 1d，收到: soon"
    )


def test_invalid_cron_error_names_the_expression() -> None:
    result = parse_schedule("61 * * * *")

    assert isinstance(result, Err)
    assert result.message.startswith("cron 表达式无效: 61 * * * *")


def test_invalid_interval_error_explains_the_duration_format() -> None:
    assert parse_schedule("every soon") == Err(
        "jobs.invalid_schedule", "时长格式应为 30s、15m、3h 或 1d，收到: soon"
    )


def test_five_field_cron_is_a_cron_schedule() -> None:
    assert parse_schedule("0 * * * *") == Ok(CronSchedule("0 * * * *"))


def test_every_text_is_an_interval_schedule() -> None:
    assert parse_schedule("every 15m") == Ok(IntervalSchedule(timedelta(minutes=15)))


@pytest.mark.parametrize(
    "text", ["", "* * * *", "61 * * * *", "every soon", "every 0m", "nonsense"]
)
def test_invalid_schedule_returns_a_coded_error(text: str) -> None:
    result = parse_schedule(text)

    assert isinstance(result, Err)
    assert result.code == "jobs.invalid_schedule"


def test_cron_fires_at_the_next_matching_local_time() -> None:
    schedule = CronSchedule("0 9 * * *")

    fired = next_fire(schedule, after=NOON_UTC, timezone=SHANGHAI)

    assert fired == datetime(2026, 12, 12, 1, 0, tzinfo=UTC)
    assert fired.utcoffset() == timedelta(hours=8)


def test_cron_is_strictly_after_a_moment_that_already_matches() -> None:
    schedule = CronSchedule("0 * * * *")

    assert next_fire(schedule, after=NOON_UTC, timezone=SHANGHAI) == NOON_UTC + timedelta(hours=1)


def test_interval_adds_its_period() -> None:
    schedule = IntervalSchedule(timedelta(minutes=15))

    fired = next_fire(schedule, after=NOON_UTC, timezone=SHANGHAI)

    assert fired == NOON_UTC + timedelta(minutes=15)


@given(moment=moments, expression=cron_expressions)
def test_cron_next_fire_is_strictly_later_and_timezone_aware(
    moment: datetime, expression: str
) -> None:
    fired = next_fire(CronSchedule(expression), after=moment, timezone=SHANGHAI)

    assert fired > moment
    assert fired.tzinfo is not None


@given(moment=moments, expression=cron_expressions)
def test_cron_fire_times_keep_advancing(moment: datetime, expression: str) -> None:
    schedule = CronSchedule(expression)
    first = next_fire(schedule, after=moment, timezone=SHANGHAI)

    assert next_fire(schedule, after=first, timezone=SHANGHAI) > first


@given(moment=moments, period=intervals)
def test_interval_next_fire_is_strictly_later(moment: datetime, period: timedelta) -> None:
    assert next_fire(IntervalSchedule(period), after=moment, timezone=SHANGHAI) > moment
