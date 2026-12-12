from __future__ import annotations

from dataclasses import dataclass

BASE_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 60.0
STABLE_RUN_SECONDS = 300.0
ALERT_WINDOW_SECONDS = 600.0
ALERT_AFTER_RESTARTS = 5


@dataclass(frozen=True)
class RestartHistory:
    exits: tuple[float, ...] = ()
    consecutive: int = 0
    last_alert: float | None = None


@dataclass(frozen=True)
class RestartDecision:
    history: RestartHistory
    delay_seconds: float
    alert: bool
    recent_exits: int


def next_restart(
    history: RestartHistory, *, exited_at: float, ran_seconds: float
) -> RestartDecision:
    consecutive = 1 if ran_seconds >= STABLE_RUN_SECONDS else history.consecutive + 1
    recent = (
        *(moment for moment in history.exits if exited_at - moment < ALERT_WINDOW_SECONDS),
        exited_at,
    )
    quiet = history.last_alert is None or exited_at - history.last_alert >= ALERT_WINDOW_SECONDS
    alert = len(recent) > ALERT_AFTER_RESTARTS and quiet
    delay = min(MAX_DELAY_SECONDS, BASE_DELAY_SECONDS * 2 ** (consecutive - 1))
    return RestartDecision(
        history=RestartHistory(
            exits=recent,
            consecutive=consecutive,
            last_alert=exited_at if alert else history.last_alert,
        ),
        delay_seconds=delay,
        alert=alert,
        recent_exits=len(recent),
    )
