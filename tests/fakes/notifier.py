from __future__ import annotations

from jobs.model import Alert
from shared.result import Err, Ok, Result


class RecordingNotifier:
    def __init__(self, *, failing: bool = False) -> None:
        self.sent: list[Alert] = []
        self.failing = failing

    def send(self, alert: Alert) -> Result[None]:
        if self.failing:
            return Err("jobs.notify_failed", "fake notifier is failing")
        self.sent.append(alert)
        return Ok(None)
