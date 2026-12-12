from __future__ import annotations


class RecordingHealthPinger:
    def __init__(self) -> None:
        self.pings = 0

    def ping(self) -> None:
        self.pings += 1
