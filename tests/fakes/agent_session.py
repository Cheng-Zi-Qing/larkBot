from __future__ import annotations

import threading
from collections.abc import Callable

from jobs.model import AgentRequest
from shared.result import Ok, Result


class ScriptedAgentSession:
    def __init__(self, result: Result[str] | None = None) -> None:
        self.result: Result[str] = result or Ok("结果")
        self.requests: list[AgentRequest] = []
        self.during_run: Callable[[threading.Event], None] = lambda cancel: None

    def run(self, request: AgentRequest, *, cancel: threading.Event) -> Result[str]:
        self.requests.append(request)
        self.during_run(cancel)
        return self.result
