from __future__ import annotations

import logging
import socket
import threading

import pytest

from jobs.healthcheck import UrlHealthPinger

HTTP_OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
HTTP_NOT_FOUND = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


def serve_one_request(
    listener: socket.socket, request_lines: list[str], reply: bytes = HTTP_OK
) -> None:
    connection, _ = listener.accept()
    with connection:
        request_lines.append(connection.recv(4096).decode("ascii").splitlines()[0])
        connection.sendall(reply)


def test_ping_performs_a_real_http_get() -> None:
    request_lines: list[str] = []
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = threading.Thread(target=serve_one_request, args=(listener, request_lines))
    server.start()
    finished = threading.Event()

    def spawn(task: object) -> None:
        def run() -> None:
            if callable(task):
                task()
            finished.set()

        threading.Thread(target=run).start()

    UrlHealthPinger(f"http://127.0.0.1:{port}/ping/abc", spawn=spawn).ping()

    assert finished.wait(10)
    server.join(10)
    listener.close()
    assert request_lines == ["GET /ping/abc HTTP/1.1"]


def test_a_non_success_status_counts_as_a_failed_ping(caplog: pytest.LogCaptureFixture) -> None:
    request_lines: list[str] = []
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = threading.Thread(
        target=serve_one_request, args=(listener, request_lines, HTTP_NOT_FOUND)
    )
    server.start()
    finished = threading.Event()

    def spawn(task: object) -> None:
        if callable(task):
            task()
        finished.set()

    with caplog.at_level(logging.WARNING):
        UrlHealthPinger(f"http://127.0.0.1:{port}/ping/abc?rid=1", spawn=spawn).ping()

    server.join(10)
    listener.close()
    assert request_lines == ["GET /ping/abc?rid=1 HTTP/1.1"]
    assert any(record.getMessage() == "jobs.healthcheck_failed" for record in caplog.records)
