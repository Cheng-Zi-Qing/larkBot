from __future__ import annotations

import io
import json
import logging
import threading
from collections.abc import Iterator

import pytest
from hypothesis import given
from hypothesis import strategies as st

from shared import log_context


@pytest.fixture
def captured() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    stream = io.StringIO()
    log_context.configure(stream=stream)
    yield stream
    root.handlers, _ = saved
    root.setLevel(saved[1])


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_each_log_line_is_json_with_the_event_name(captured: io.StringIO) -> None:
    logging.getLogger("bot.router").warning("bot.reply_lost request_id=%s", "r1")

    [entry] = lines(captured)
    assert entry["event"] == "bot.reply_lost"
    assert entry["level"] == "WARNING"
    assert entry["logger"] == "bot.router"
    assert entry["message"] == "bot.reply_lost request_id=r1"


def test_bound_ids_are_added_to_every_line(captured: io.StringIO) -> None:
    with log_context.bound(job_id="backup"), log_context.bound(run_id="run-1"):
        logging.getLogger("jobs").info("jobs.started")
    logging.getLogger("jobs").info("jobs.idle")

    first, second = lines(captured)
    assert first["jobId"] == "backup"
    assert first["runId"] == "run-1"
    assert "jobId" not in second


def test_ids_do_not_leak_between_threads(captured: io.StringIO) -> None:
    def other_thread() -> None:
        logging.getLogger("bot").info("bot.other")

    with log_context.bound(request_id="req_1"):
        worker = threading.Thread(target=other_thread)
        worker.start()
        worker.join()

    [entry] = lines(captured)
    assert "requestId" not in entry


def test_exceptions_are_kept_in_the_line(captured: io.StringIO) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("jobs").exception("jobs.task_failed")

    [entry] = lines(captured)
    assert "ValueError: boom" in str(entry["exception"])


@given(st.text(), st.text(min_size=1))
def test_any_message_and_id_round_trip_as_json(message: str, request_id: str) -> None:
    record = logging.LogRecord("bot", logging.INFO, __file__, 1, "%s", (message,), None)
    with log_context.bound(request_id=request_id):
        entry = json.loads(log_context.JsonLinesFormatter().format(record))

    assert entry["message"] == message
    assert entry["requestId"] == request_id
