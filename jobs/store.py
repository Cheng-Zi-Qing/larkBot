from __future__ import annotations

import io
import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.tokens import CommentToken

from jobs.spec import InvalidJobsFile, JobsFile, parse_jobs_file
from shared.result import Err, Ok, Result

MAPPING_INDENT = 2
SEQUENCE_INDENT = 4
SEQUENCE_OFFSET = 2
COMMENT_AFTER = 2
COMMENTS_BEFORE_VALUE = 3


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

    def remove(self, job_id: str) -> Result[str]:
        with self._lock:
            return self._write_removal(job_id)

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
        loaded = self._load_document()
        if isinstance(loaded, Err):
            return loaded
        yaml, document = loaded.value
        index = _index_of(document, job_id)
        if index is None:
            return _unknown_job(job_id)
        document["jobs"][index]["enabled"] = enabled
        self._replace_file(yaml, document)
        return Ok(None)

    def _write_removal(self, job_id: str) -> Result[str]:
        loaded = self._load_document()
        if isinstance(loaded, Err):
            return loaded
        yaml, document = loaded.value
        index = _index_of(document, job_id)
        if index is None:
            return _unknown_job(job_id)
        entries = document["jobs"]
        next_comment = _split_trailing_comment(entries[index])
        snippet = _dump(yaml, [entries[index]])
        del entries[index]
        _hand_over_comment(document, index, next_comment)
        self._replace_file(yaml, document)
        return Ok(snippet)

    def _load_document(self) -> Result[tuple[YAML, Any]]:
        if not self._path.exists():
            return Err("jobs.unknown_job", "jobs.yaml 不存在")
        yaml = _round_trip_yaml()
        try:
            return Ok((yaml, yaml.load(self._path.read_text(encoding="utf-8"))))
        except YAMLError as error:
            return Err("jobs.invalid_yaml", f"无法解析 jobs.yaml: {error}")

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


def _index_of(document: Any, job_id: str) -> int | None:
    entries = (document or {}).get("jobs") or []
    return next((index for index, job in enumerate(entries) if job.get("id") == job_id), None)


def _split_trailing_comment(entry: Any) -> CommentToken | None:
    key = _last_key(entry)
    token = _comment_after(entry, key)
    if token is None:
        return None
    own, _, following = token.value.partition("\n")
    _set_comment_after(entry, key, CommentToken(f"{own}\n", token.start_mark) if own else None)
    return CommentToken(following, token.start_mark) if following.strip() else None


def _hand_over_comment(document: Any, index: int, comment: CommentToken | None) -> None:
    entries = document["jobs"]
    holder, key = (
        (entries[index - 1], _last_key(entries[index - 1])) if index else (document, "jobs")
    )
    token = _comment_after(holder, key)
    own = token.value.partition("\n")[0] if token is not None and entries else ""
    following = comment.value if comment is not None else ""
    mark = token.start_mark if token is not None else comment.start_mark if comment else None
    text = f"{own}\n{following}"
    _set_comment_after(holder, key, CommentToken(text, mark) if text.strip() else None)
    if index == 0:
        entries.ca.comment = None
        document.ca.items[key][COMMENTS_BEFORE_VALUE] = None


def _comment_after(mapping: Any, key: object) -> CommentToken | None:
    slot = mapping.ca.items.get(key)
    return slot[COMMENT_AFTER] if slot else None


def _set_comment_after(mapping: Any, key: object, token: CommentToken | None) -> None:
    slot = mapping.ca.items.setdefault(key, [None, None, None, None])
    slot[COMMENT_AFTER] = token


def _last_key(entry: Any) -> object:
    return list(entry.keys())[-1]


def _dump(yaml: YAML, value: object) -> str:
    buffer = io.StringIO()
    yaml.dump(value, buffer)
    return buffer.getvalue()


def _unknown_job(job_id: str) -> Err:
    return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
