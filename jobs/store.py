from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from jobs.spec import InvalidJobsFile, JobsFile, parse_jobs_file
from shared.result import Err, Ok, Result

MAPPING_INDENT = 2
SEQUENCE_INDENT = 4
SEQUENCE_OFFSET = 2


class YamlJobsStore:
    def __init__(self, path: Path, *, on_invalid: Callable[[Err], None]) -> None:
        self._path = path
        self._on_invalid = on_invalid
        self._lock = threading.Lock()
        self._loaded = JobsFile()
        self._has_loaded = False
        self._seen_signature: tuple[int, int] | None = None

    def current(self) -> JobsFile:
        with self._lock:
            return self._reload_if_changed()

    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]:
        with self._lock:
            return self._write_enabled(job_id, enabled=enabled)

    def _reload_if_changed(self) -> JobsFile:
        try:
            stat = self._path.stat()
        except FileNotFoundError:
            self._seen_signature = None
            return JobsFile()
        signature = (stat.st_mtime_ns, stat.st_size)
        if signature == self._seen_signature:
            return self._loaded
        self._seen_signature = signature
        text = self._path.read_text(encoding="utf-8")
        parsed = parse_jobs_file(text)
        if isinstance(parsed, Ok) and not text.strip() and self._loaded.jobs:
            parsed = Err("jobs.empty_file", "jobs.yaml 变成了空文件")
        if isinstance(parsed, Err):
            self._on_invalid(
                InvalidJobsFile(parsed.code, parsed.message, kept_previous=self._has_loaded)
            )
        else:
            self._loaded = parsed.value
            self._has_loaded = True
        return self._loaded

    def _write_enabled(self, job_id: str, *, enabled: bool) -> Result[None]:
        if not self._path.exists():
            return _unknown_job(job_id)
        yaml = _round_trip_yaml()
        try:
            document = yaml.load(self._path.read_text(encoding="utf-8"))
        except YAMLError as error:
            return Err("jobs.invalid_yaml", f"无法解析 jobs.yaml: {error}")
        entry = next(
            (job for job in (document or {}).get("jobs", []) if job.get("id") == job_id), None
        )
        if entry is None:
            return _unknown_job(job_id)
        entry["enabled"] = enabled
        self._replace_file(yaml, document)
        return Ok(None)

    def _replace_file(self, yaml: YAML, document: object) -> None:
        descriptor, temp_name = tempfile.mkstemp(
            dir=self._path.parent, prefix=".jobs-", suffix=".tmp"
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                yaml.dump(document, handle)
            shutil.copymode(self._path, temp_name)
            os.replace(temp_name, self._path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def _round_trip_yaml() -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.indent(mapping=MAPPING_INDENT, sequence=SEQUENCE_INDENT, offset=SEQUENCE_OFFSET)
    return yaml


def _unknown_job(job_id: str) -> Err:
    return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
