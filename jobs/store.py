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
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.tokens import CommentToken

from jobs.spec import InvalidJobsFile, JobsFile, parse_jobs_file
from shared.result import Err, Ok, Result

MAPPING_INDENT = 2
SEQUENCE_INDENT = 4
SEQUENCE_OFFSET = 2
COMMENT_AFTER = 2
COMMENT_AFTER_ITEM = 0
COMMENTS_BEFORE_VALUE = 3
EMPTY_JOBS = "\njobs:\n"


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

    def add(self, job_yaml: str) -> Result[None]:
        with self._lock:
            return self._write_addition(job_yaml)

    def replace(self, job_id: str, job_yaml: str) -> Result[str]:
        with self._lock:
            return self._write_replacement(job_id, job_yaml)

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
        return self._replace_file(yaml, document)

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
        replaced = self._replace_file(yaml, document)
        return replaced if isinstance(replaced, Err) else Ok(snippet)

    def _write_addition(self, job_yaml: str) -> Result[None]:
        loaded = self._load_document() if self._path.exists() else Ok(_empty_document())
        if isinstance(loaded, Err):
            return loaded
        yaml, document = loaded.value
        if document is None:
            document = yaml.load(self._path.read_text(encoding="utf-8") + EMPTY_JOBS)
        entry = _entry_of(yaml, job_yaml)
        if isinstance(entry, Err):
            return entry
        if _index_of(document, entry.value.get("id")) is not None:
            return Err("jobs.job_exists", f"已经有这个任务: {entry.value.get('id')}")
        if document.get("jobs") is None:
            document["jobs"] = CommentedSeq()
        document["jobs"].append(entry.value)
        return self._replace_file(yaml, document)

    def _write_replacement(self, job_id: str, job_yaml: str) -> Result[str]:
        loaded = self._load_document()
        if isinstance(loaded, Err):
            return loaded
        yaml, document = loaded.value
        index = _index_of(document, job_id)
        if index is None:
            return _unknown_job(job_id)
        entry = _entry_of(yaml, job_yaml)
        if isinstance(entry, Err):
            return entry
        if entry.value.get("id") != job_id:
            return Err("jobs.id_changed", f"修改时不能改任务 id（原来是 {job_id}）")
        entries = document["jobs"]
        previous = _dump(yaml, [entries[index]])
        entries[index] = entry.value
        replaced = self._replace_file(yaml, document)
        return replaced if isinstance(replaced, Err) else Ok(previous)

    def _load_document(self) -> Result[tuple[YAML, Any]]:
        if not self._path.exists():
            return Err("jobs.unknown_job", "jobs.yaml 不存在")
        yaml = _round_trip_yaml()
        try:
            return Ok((yaml, yaml.load(self._path.read_text(encoding="utf-8"))))
        except YAMLError as error:
            return Err("jobs.invalid_yaml", f"无法解析 jobs.yaml: {error}")

    def _replace_file(self, yaml: YAML, document: object) -> Result[None]:
        text = _dump(yaml, document)
        checked = parse_jobs_file(text)
        if isinstance(checked, Err):
            return Err(
                "jobs.rewrite_invalid", f"改写后的 jobs.yaml 无效，没有写入: {checked.message}"
            )
        descriptor, temp_name = tempfile.mkstemp(
            dir=self._path.parent, prefix=".jobs-", suffix=".tmp"
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(text)
            if self._path.exists():
                shutil.copymode(self._path, temp_name)
            os.replace(temp_name, self._path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
        return Ok(None)


def _round_trip_yaml() -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.indent(mapping=MAPPING_INDENT, sequence=SEQUENCE_INDENT, offset=SEQUENCE_OFFSET)
    return yaml


def _empty_document() -> tuple[YAML, Any]:
    return _round_trip_yaml(), CommentedMap({"jobs": CommentedSeq()})


def _entry_of(yaml: YAML, job_yaml: str) -> Result[CommentedMap]:
    try:
        entry = yaml.load(job_yaml)
    except YAMLError as error:
        return Err("jobs.invalid_yaml", f"无法解析任务的 YAML: {error}")
    if isinstance(entry, CommentedSeq) and len(entry) == 1:
        entry = entry[0]
    if not isinstance(entry, CommentedMap):
        return Err(
            "jobs.not_a_job", "job_yaml 要是一个任务的 YAML 映射（id、name、schedule 等字段）"
        )
    return Ok(entry)


def _index_of(document: Any, job_id: object) -> int | None:
    entries = (document or {}).get("jobs") or []
    return next((index for index, job in enumerate(entries) if job.get("id") == job_id), None)


def _split_trailing_comment(entry: Any) -> CommentToken | None:
    anchor = _tail_anchor(entry)
    token = _comment_at(anchor)
    if token is None:
        return None
    own, _, following = token.value.partition("\n")
    _set_comment_at(anchor, CommentToken(f"{own}\n", token.start_mark) if own else None)
    return CommentToken(following, token.start_mark) if following.strip() else None


def _hand_over_comment(document: Any, index: int, comment: CommentToken | None) -> None:
    entries = document["jobs"]
    if not entries:
        entries.ca.items.clear()
        entries.ca.comment = None
        _set_comment_at((document, "jobs", COMMENT_AFTER), None)
        document.ca.items["jobs"][COMMENTS_BEFORE_VALUE] = None
        return
    anchor = _tail_anchor(entries[index - 1]) if index else (document, "jobs", COMMENT_AFTER)
    token = _comment_at(anchor)
    own = token.value.partition("\n")[0] if token is not None else ""
    following = comment.value if comment is not None else ""
    mark = token.start_mark if token is not None else comment.start_mark if comment else None
    text = f"{own}\n{following}"
    _set_comment_at(anchor, CommentToken(text, mark) if text.strip() else None)
    if index == 0:
        entries.ca.comment = None
        document.ca.items["jobs"][COMMENTS_BEFORE_VALUE] = None


def _tail_anchor(entry: Any) -> tuple[Any, object, int]:
    container: Any = entry
    key: object = list(entry.keys())[-1]
    while isinstance(value := container[key], CommentedMap | CommentedSeq) and value:
        container = value
        key = list(value.keys())[-1] if isinstance(value, CommentedMap) else len(value) - 1
    position = COMMENT_AFTER if isinstance(container, CommentedMap) else COMMENT_AFTER_ITEM
    return container, key, position


def _comment_at(anchor: tuple[Any, object, int]) -> CommentToken | None:
    container, key, position = anchor
    slot = container.ca.items.get(key)
    return slot[position] if slot else None


def _set_comment_at(anchor: tuple[Any, object, int], token: CommentToken | None) -> None:
    container, key, position = anchor
    slot = container.ca.items.setdefault(key, [None, None, None, None])
    slot[position] = token


def _dump(yaml: YAML, value: object) -> str:
    buffer = io.StringIO()
    yaml.dump(value, buffer)
    return buffer.getvalue()


def _unknown_job(job_id: str) -> Err:
    return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
