from __future__ import annotations

import socket
import threading
from pathlib import Path

from jobs.settings import JobsSettings
from jobs.wiring import SystemClock, start
from tests.fakes.notifier import RecordingNotifier

HTTP_OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"


def test_a_started_runtime_pings_the_configured_healthcheck(tmp_path: Path) -> None:
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    request_lines: list[str] = []
    received = threading.Event()

    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            request_lines.append(connection.recv(4096).decode("ascii").splitlines()[0])
            connection.sendall(HTTP_OK)
        received.set()

    threading.Thread(target=serve, daemon=True).start()
    settings = JobsSettings(
        owner_open_id="ou_owner",
        jobs_file=tmp_path / "jobs.yaml",
        db_path=tmp_path / "jobs.db",
        log_dir=tmp_path / "logs",
        max_workers=1,
        healthcheck_url=f"http://127.0.0.1:{port}/ping/xyz",
    )

    runtime = start(
        settings,
        notifier=RecordingNotifier(),
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=lambda group_id: None,
        version="9.9.9",
        parent_env={},
    )
    try:
        assert received.wait(10)
    finally:
        runtime.shutdown()
        listener.close()
    assert request_lines == ["GET /ping/xyz HTTP/1.1"]
