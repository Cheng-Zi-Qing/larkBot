from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

HEALTHCHECK_TIMEOUT_SECONDS = 10.0
HTTP_ERROR_STATUS = 400


def fetch_url(url: str, timeout: float) -> None:
    parts = urlsplit(url)
    connect = HTTPSConnection if parts.scheme == "https" else HTTPConnection
    connection = connect(parts.hostname or "", parts.port, timeout=timeout)
    try:
        connection.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""))
        response = connection.getresponse()
        response.read()
    finally:
        connection.close()
    if response.status >= HTTP_ERROR_STATUS:
        raise OSError(f"healthcheck returned HTTP {response.status}")


def spawn_daemon_thread(task: Callable[[], None]) -> None:
    threading.Thread(target=task, name="healthcheck-ping", daemon=True).start()


class UrlHealthPinger:
    def __init__(
        self,
        url: str,
        *,
        fetch: Callable[[str, float], None] = fetch_url,
        spawn: Callable[[Callable[[], None]], None] = spawn_daemon_thread,
    ) -> None:
        self._url = url
        self._fetch = fetch
        self._spawn = spawn
        self._lock = threading.Lock()
        self._in_flight = False

    def ping(self) -> None:
        with self._lock:
            if self._in_flight:
                return
            self._in_flight = True
        try:
            self._spawn(self._request)
        except Exception:
            self._release()
            raise

    def _request(self) -> None:
        try:
            self._fetch(self._url, HEALTHCHECK_TIMEOUT_SECONDS)
        except Exception:
            logger.warning("jobs.healthcheck_failed", exc_info=True)
        finally:
            self._release()

    def _release(self) -> None:
        with self._lock:
            self._in_flight = False
