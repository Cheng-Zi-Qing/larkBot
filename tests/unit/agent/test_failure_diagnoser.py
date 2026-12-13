from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent.diagnosis import (
    DIAGNOSIS_COOLDOWN,
    DIAGNOSIS_READS,
    KEPT_DIAGNOSES,
    DiagnosisLog,
    FailureDiagnoser,
)
from jobs.model import AgentRequest, Alert, AlertKind, RunStatus
from jobs.scripts import ScriptStore
from shared.result import Err, Ok, Result
from tests.builders import build_job, build_run
from tests.unit.jobs.test_interactive_cards import markdown_of

T0 = datetime(2026, 12, 13, 8, 0, tzinfo=UTC)
JOB = build_job(id="x-stats", name="同步数据")
RUN = build_run(run_id="run-9", job_id="x-stats", status=RunStatus.FAILED, output_tail="boom\n")


@dataclass
class FakeAgent:
    answer: Result[str] | Exception
    requests: list[tuple[AgentRequest, frozenset[str], str]] = field(default_factory=list)

    def run_read_only(
        self, request: AgentRequest, *, reads: frozenset[str], rules: str, cancel: threading.Event
    ) -> Result[str]:
        self.requests.append((request, reads, rules))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@dataclass
class Outbox:
    sent: list[Alert] = field(default_factory=list)

    def send(self, alert: Alert) -> Result[None]:
        self.sent.append(alert)
        return Ok(None)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def diagnoser(
    agent: FakeAgent,
    tmp_path: Path,
    *,
    clock: Clock | None = None,
    cancel: threading.Event | None = None,
    queued: list[Callable[[], None]] | None = None,
) -> tuple[FailureDiagnoser, Outbox, DiagnosisLog]:
    outbox, log = Outbox(), DiagnosisLog()

    def submit(task: Callable[[], None]) -> object:
        if queued is None:
            task()
        else:
            queued.append(task)
        return None

    built = FailureDiagnoser(
        agent=agent,
        notifier=outbox,
        scripts=ScriptStore(tmp_path),
        log=log,
        submit=submit,
        cancel=cancel or threading.Event(),
        clock=clock or Clock(),
    )
    return built, outbox, log


def test_a_first_failure_is_diagnosed_read_only_and_sent(tmp_path: Path) -> None:
    agent = FakeAgent(Ok("  原因：缺 node\n建议：装上 node  "))
    built, outbox, log = diagnoser(agent, tmp_path)

    built.first_failure(JOB, RUN, timezone="UTC")

    [(request, reads, rules)] = agent.requests
    assert reads == DIAGNOSIS_READS
    assert reads == {"local_list", "local_search", "local_read", "get_script"}
    assert request.run_id == "run-9:diagnosis"
    assert request.allow_web is False
    assert request.allow_write == ()
    assert "boom" in request.prompt
    assert "[无人值守诊断]" in rules
    [alert] = outbox.sent
    assert alert.kind is AlertKind.DIAGNOSIS
    assert alert.card_json is not None
    assert "原因：缺 node\n建议：装上 node" in markdown_of(json.loads(alert.card_json))
    assert log.find("run-9") == "原因：缺 node\n建议：装上 node"


def test_an_unfinished_diagnosis_still_offers_the_discussion(tmp_path: Path) -> None:
    for answer, reason in (
        (Err("jobs.agent_rounds_exceeded", "超过 8 轮还没完成"), "超过 8 轮还没完成"),
        (RuntimeError("llm down"), "RuntimeError"),
        (Ok("   "), "模型没有给出结论"),
    ):
        built, outbox, log = diagnoser(FakeAgent(answer), tmp_path)

        built.first_failure(JOB, RUN, timezone="UTC")

        assert (
            log.find("run-9")
            == f"自动诊断没做完（{reason}）。可以点「讨论修复」直接在对话里一起看。"
        )
        assert len(outbox.sent) == 1


def test_the_log_keeps_only_recent_diagnoses() -> None:
    log = DiagnosisLog()
    for number in range(KEPT_DIAGNOSES + 1):
        log.record(f"run-{number}", f"d{number}")

    assert log.find("run-0") is None
    assert log.find("run-1") == "d1"
    assert log.find(f"run-{KEPT_DIAGNOSES}") == f"d{KEPT_DIAGNOSES}"


def test_a_job_is_diagnosed_at_most_once_per_cooldown(tmp_path: Path) -> None:
    clock = Clock()
    agent = FakeAgent(Ok("原因：x"))
    built, outbox, _ = diagnoser(agent, tmp_path, clock=clock)
    other = build_job(id="other")

    built.first_failure(JOB, RUN, timezone="UTC")
    clock.now = T0 + DIAGNOSIS_COOLDOWN - timedelta(seconds=1)
    built.first_failure(JOB, RUN, timezone="UTC")
    built.first_failure(other, RUN, timezone="UTC")
    clock.now = T0 + DIAGNOSIS_COOLDOWN
    built.first_failure(JOB, RUN, timezone="UTC")

    assert [request.job_id for request, _, _ in agent.requests] == ["x-stats", "other", "x-stats"]
    assert len(outbox.sent) == 3


def test_a_job_waiting_in_the_queue_is_not_queued_twice(tmp_path: Path) -> None:
    clock = Clock()
    queued: list[Callable[[], None]] = []
    built, _, _ = diagnoser(FakeAgent(Ok("原因：x")), tmp_path, clock=clock, queued=queued)

    built.first_failure(JOB, RUN, timezone="UTC")
    clock.now = T0 + DIAGNOSIS_COOLDOWN
    built.first_failure(JOB, RUN, timezone="UTC")
    queued[0]()
    built.first_failure(JOB, RUN, timezone="UTC")

    assert len(queued) == 2


def test_a_diagnosis_cut_short_by_shutdown_sends_nothing(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    built, outbox, _ = diagnoser(
        FakeAgent(Err("jobs.agent_cancelled", "已取消")), tmp_path, cancel=cancel
    )

    built.first_failure(JOB, RUN, timezone="UTC")

    assert outbox.sent == []
