from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from shared.result import Err, Ok, Result

DEFAULT_JOBS_FILE = "./data/jobs.yaml"
DEFAULT_DB_PATH = "./data/jobs.db"
DEFAULT_LOG_DIR = "./data/job-logs"
DEFAULT_SCRIPTS_DIR = "./data/scripts"
DEFAULT_MAX_WORKERS = 4
HEALTHCHECK_SCHEMES = ("http://", "https://")


@dataclass(frozen=True)
class JobsSettings:
    owner_open_id: str
    jobs_file: Path
    db_path: Path
    log_dir: Path
    max_workers: int
    healthcheck_url: str | None = None
    scripts_dir: Path = Path(DEFAULT_SCRIPTS_DIR)


def load_settings(env: Mapping[str, str]) -> Result[JobsSettings]:
    owner_open_id = env.get("OWNER_OPEN_ID", "").strip()
    if not owner_open_id:
        return Err("jobs.owner_open_id_missing", "OWNER_OPEN_ID 未设置：只有主人的消息会被处理")
    workers = _parse_workers(env.get("JOBS_MAX_WORKERS", str(DEFAULT_MAX_WORKERS)))
    if isinstance(workers, Err):
        return workers
    healthcheck_url = _parse_healthcheck_url(env.get("HEALTHCHECK_URL", ""))
    if isinstance(healthcheck_url, Err):
        return healthcheck_url
    return Ok(
        JobsSettings(
            owner_open_id=owner_open_id,
            jobs_file=Path(env.get("JOBS_FILE", DEFAULT_JOBS_FILE)),
            db_path=Path(env.get("JOBS_DB_PATH", DEFAULT_DB_PATH)),
            log_dir=Path(env.get("JOBS_LOG_DIR", DEFAULT_LOG_DIR)),
            max_workers=workers.value,
            healthcheck_url=healthcheck_url.value,
            scripts_dir=Path(env.get("JOBS_SCRIPTS_DIR", DEFAULT_SCRIPTS_DIR)),
        )
    )


def _parse_workers(raw_workers: str) -> Result[int]:
    if raw_workers.isdecimal() and int(raw_workers) > 0:
        return Ok(int(raw_workers))
    return Err("jobs.invalid_setting", f"JOBS_MAX_WORKERS 必须是正整数，收到: {raw_workers}")


def _parse_healthcheck_url(raw_url: str) -> Result[str | None]:
    url = raw_url.strip()
    if not url:
        return Ok(None)
    if url.startswith(HEALTHCHECK_SCHEMES):
        return Ok(url)
    return Err(
        "jobs.invalid_setting", f"HEALTHCHECK_URL 必须以 http:// 或 https:// 开头，收到: {url}"
    )
