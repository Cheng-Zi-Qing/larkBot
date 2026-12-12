from __future__ import annotations

from collections.abc import Sequence


class RecordingProcessGroups:
    def __init__(self) -> None:
        self.terminated: list[int] = []

    def terminate(self, process_group_ids: Sequence[int]) -> None:
        self.terminated.extend(process_group_ids)
