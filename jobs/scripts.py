from __future__ import annotations

import os
import re
import stat
import tempfile
from pathlib import Path

from jobs.script_spec import SCRIPT_NAME_PATTERN, ScriptWrite, names_problem
from shared.result import Err, Ok, Result

SCRIPT_MODE = 0o700
FOLDER_MODE = 0o700
MAX_SHOWN_SCRIPTS = 5
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
MAX_SCRIPT_BYTES = 256 * 1024


class ScriptStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    def directory(self, job_id: str) -> Path:
        return self._root / job_id

    def path(self, job_id: str, file_name: str) -> Path:
        return self.directory(job_id) / file_name

    def read(self, job_id: str, file_name: str) -> Result[str | None]:
        problem = names_problem(job_id, file_name) or self._folder_problem(job_id)
        if problem is not None:
            return problem
        path = self.path(job_id, file_name)
        try:
            fd = os.open(path, READ_FLAGS)
        except FileNotFoundError:
            return Ok(None)
        except OSError as error:
            return Err("scripts.not_regular", f"{path} 不是普通文件或打不开：{error.strerror}")
        try:
            return _plain_text(fd, path)
        finally:
            os.close(fd)

    def names(self, job_id: str) -> list[str]:
        folder = self.directory(job_id)
        if names_problem(job_id, "x.sh") is not None or self._folder_problem(job_id) is not None:
            return []
        if not folder.exists():
            return []
        return sorted(
            entry.name
            for entry in os.scandir(folder)
            if re.fullmatch(SCRIPT_NAME_PATTERN, entry.name) and _is_single_file(entry)
        )

    def write(self, write: ScriptWrite) -> Result[Path]:
        current = self.read(write.job_id, write.file_name)
        if isinstance(current, Err):
            return current
        if current.value != write.previous:
            return Err("scripts.changed_meanwhile", "确认前脚本被改过了，请重新提议一次")
        folder = self._prepared_folder(write.job_id)
        if isinstance(folder, Err):
            return folder
        path = folder.value / write.file_name
        try:
            _replace_with(path, write.content)
        except OSError as error:
            return Err("scripts.write_failed", f"写入 {path} 失败：{error.strerror}")
        return Ok(path)

    def _folder_problem(self, job_id: str) -> Err | None:
        for folder in (self._root, self.directory(job_id)):
            try:
                info = os.lstat(folder)
            except FileNotFoundError:
                return None
            if not stat.S_ISDIR(info.st_mode):
                return Err("scripts.not_regular", f"{folder} 不是普通目录（可能是符号链接）")
        return None

    def _prepared_folder(self, job_id: str) -> Result[Path]:
        folder = self.directory(job_id)
        try:
            self._root.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
            folder.mkdir(mode=FOLDER_MODE, exist_ok=True)
        except OSError as error:
            return Err("scripts.write_failed", f"建目录 {folder} 失败：{error.strerror}")
        problem = self._folder_problem(job_id)
        if problem is not None:
            return problem
        os.chmod(folder, FOLDER_MODE)
        return Ok(folder)


def _is_single_file(entry: os.DirEntry[str]) -> bool:
    info = entry.stat(follow_symlinks=False)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _plain_text(fd: int, path: Path) -> Result[str | None]:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        return Err("scripts.not_regular", f"{path} 不是普通文件或有多个硬链接，不能读写")
    if info.st_size > MAX_SCRIPT_BYTES:
        return Err("scripts.unreadable", f"{path} 太大，不像是 bot 写的脚本")
    raw = os.read(fd, MAX_SCRIPT_BYTES + 1)
    try:
        return Ok(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return Err("scripts.unreadable", f"{path} 不是 UTF-8 文本")


def _replace_with(path: Path, content: str) -> None:
    fd, staged = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(staged, SCRIPT_MODE)
        os.replace(staged, path)
    except BaseException:
        Path(staged).unlink(missing_ok=True)
        raise
