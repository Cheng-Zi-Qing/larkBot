from __future__ import annotations

import fcntl
import os
import re
import stat
from fnmatch import fnmatchcase
from pathlib import Path

from local_files.policy import LocalAccess, name_key
from shared.hidden_text import has_invisible_characters
from shared.result import Err, Ok, Result

MAX_LISTED = 200
MAX_MATCHES = 50
MAX_SEARCH_ENTRIES = 20_000
MAX_SEARCH_TOTAL_BYTES = 50 * 1024 * 1024
MAX_SEARCHED_BYTES = 512 * 1024
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_READ_LINES = 1000
DEFAULT_READ_LINES = 400
MAX_READ_CHARS = 30_000
MAX_MATCH_CHARS = 200
BINARY_PROBE_BYTES = 8192
READ_CHUNK_BYTES = 65_536
PATH_BUFFER_BYTES = 1024
OPEN_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC
PRIVATE_KEY_MARK = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")
SKIPPED_DIRS = frozenset(
    {"node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
)
SEARCH_CUT_NOTE = "……要搜的文件太多，只搜了一部分；缩小目录再搜"


def resolve(access: LocalAccess, path_text: str) -> Result[Path]:
    text = path_text.strip()
    relative = (
        text.removeprefix("~").lstrip("/") if text in {"", "~"} or text.startswith("~/") else text
    )
    candidate = Path(relative)
    if not candidate.is_absolute():
        candidate = access.home / candidate
    resolved = candidate.resolve()
    refusal = access.refusal(resolved)
    if refusal is not None:
        return refusal
    if not resolved.exists():
        return Err("local.not_found", f"{resolved} 不存在")
    return Ok(resolved)


def checked_directory(access: LocalAccess, path_text: str) -> Result[Path]:
    found = resolve(access, path_text)
    if isinstance(found, Err):
        return found
    opened = _open_checked(access, found.value)
    if isinstance(opened, Err):
        return opened
    fd, real = opened.value
    try:
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            return Err("local.not_a_directory", f"{real} 不是目录")
        return Ok(real)
    finally:
        os.close(fd)


def list_directory(access: LocalAccess, path_text: str) -> Result[str]:
    found = checked_directory(access, path_text)
    if isinstance(found, Err):
        return found
    entries = sorted(found.value.iterdir(), key=lambda entry: (not entry.is_dir(), entry.name))
    visible = [entry for entry in entries if not access.hides(entry.resolve())]
    lines = [_entry_line(entry) for entry in visible[:MAX_LISTED]]
    hidden = len(entries) - len(visible)
    if len(visible) > MAX_LISTED:
        lines.append(f"……还有 {len(visible) - MAX_LISTED} 项没列出")
    if hidden:
        lines.append(f"（另有 {hidden} 项可能含密钥或凭据，不显示）")
    return Ok(f"{found.value}\n" + ("\n".join(lines) or "（空目录）"))


def search(
    access: LocalAccess, path_text: str, *, name_glob: str = "", contains: str = ""
) -> Result[str]:
    found = checked_directory(access, path_text)
    if isinstance(found, Err):
        return found
    if not name_glob and not contains:
        return Err("local.empty_search", "name_glob 和 contains 至少给一个")
    paths, cut = _candidates(access, found.value)
    named = [path for path in paths if not name_glob or _matches_glob(path, name_glob)]
    matches, scan_cut = (
        _content_matches(access, named, contains) if contains else ([str(p) for p in named], False)
    )
    shown = matches[:MAX_MATCHES]
    if len(matches) > MAX_MATCHES:
        shown.append(f"……只显示前 {MAX_MATCHES} 条")
    if cut or scan_cut:
        shown.append(SEARCH_CUT_NOTE)
    return Ok("\n".join(shown) or "没有找到")


def read_file(
    access: LocalAccess, path_text: str, *, start_line: int = 1, max_lines: int = DEFAULT_READ_LINES
) -> Result[str]:
    found = resolve(access, path_text)
    if isinstance(found, Err):
        return found
    raw = _read_regular(access, found.value, max_bytes=MAX_READ_BYTES)
    if isinstance(raw, Err):
        return raw
    path = found.value
    lines = raw.value.decode("utf-8", errors="replace").splitlines()
    first = max(start_line, 1)
    shown = lines[first - 1 : first - 1 + min(max(max_lines, 1), MAX_READ_LINES)]
    body = "\n".join(f"{number}\t{line}" for number, line in enumerate(shown, first))
    last = first + len(shown) - 1
    header = f"{path}（第 {first} 到 {last} 行，共 {len(lines)} 行）"
    return Ok(f"{header}\n{body[:MAX_READ_CHARS]}")


def check_upload(access: LocalAccess, path_text: str) -> Result[Path]:
    text = path_text
    if text != text.strip() or has_invisible_characters(text) or "\t" in text or "\n" in text:
        return Err("local.hidden_characters", "要上传的文件路径前后有空白或看不见的字符")
    if not text.startswith("/"):
        return Err("local.not_absolute", f"要上传的文件得写完整路径（以 / 开头），现在是「{text}」")
    found = resolve(access, text)
    if isinstance(found, Err):
        return found
    opened = _open_checked(access, found.value)
    if isinstance(opened, Err):
        return opened
    fd, real = opened.value
    try:
        return _uploadable(fd, real)
    finally:
        os.close(fd)


def _uploadable(fd: int, path: Path) -> Result[Path]:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        return Err("local.not_a_file", f"{path} 不是普通文件")
    if info.st_nlink > 1:
        return Err("local.denied", f"{path} 有多个硬链接，可能就是某个密钥文件，不能上传")
    if info.st_size > MAX_UPLOAD_BYTES:
        return Err("local.too_large", f"{path} 太大，不能上传")
    if PRIVATE_KEY_MARK.search(_read_up_to(fd, MAX_UPLOAD_BYTES)):
        return Err("local.denied", f"{path} 里有私钥，不能上传")
    return Ok(path)


def _open_checked(access: LocalAccess, path: Path) -> Result[tuple[int, Path]]:
    try:
        fd = os.open(path, OPEN_FLAGS)
    except FileNotFoundError:
        return Err("local.not_found", f"{path} 不存在")
    except OSError as error:
        return Err("local.unreadable", f"{path} 打不开：{error.strerror}")
    real = _real_path(fd)
    refusal = access.refusal(real)
    if refusal is not None:
        os.close(fd)
        return refusal
    return Ok((fd, real))


def _real_path(fd: int) -> Path:
    get_path = getattr(fcntl, "F_GETPATH", None)
    if get_path is None:
        return Path(os.readlink(f"/proc/self/fd/{fd}"))
    raw = fcntl.fcntl(fd, get_path, bytes(PATH_BUFFER_BYTES))
    return Path(os.fsdecode(raw.split(b"\0", 1)[0]))


def _read_regular(access: LocalAccess, path: Path, *, max_bytes: int) -> Result[bytes]:
    opened = _open_checked(access, path)
    if isinstance(opened, Err):
        return opened
    fd, real = opened.value
    try:
        return _regular_bytes(fd, real, max_bytes=max_bytes)
    finally:
        os.close(fd)


def _regular_bytes(fd: int, path: Path, *, max_bytes: int) -> Result[bytes]:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        return Err("local.not_a_file", f"{path} 不是普通文件")
    if info.st_nlink > 1:
        return Err("local.denied", f"{path} 有多个硬链接，可能就是某个密钥文件，不能读")
    if info.st_size > max_bytes:
        return Err("local.too_large", f"{path} 太大，先用 local_search 找到要看的行")
    raw = _read_up_to(fd, max_bytes)
    if PRIVATE_KEY_MARK.search(raw):
        return Err("local.denied", f"{path} 里有私钥，不能读")
    if b"\0" in raw[:BINARY_PROBE_BYTES]:
        return Err("local.not_text", f"{path} 不是文本文件")
    return Ok(raw)


def _read_up_to(fd: int, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total <= max_bytes:
        chunk = os.read(fd, READ_CHUNK_BYTES)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)[:max_bytes]


def _candidates(access: LocalAccess, top: Path) -> tuple[list[Path], bool]:
    found: list[Path] = []
    seen = 0
    for directory, subdirectories, names in os.walk(top):
        here = Path(directory)
        seen += len(subdirectories) + len(names)
        if seen > MAX_SEARCH_ENTRIES:
            return found, True
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if name not in SKIPPED_DIRS and not access.hides(here / name)
        )
        found += [
            here / name
            for name in sorted(names)
            if _is_regular(here / name) and not access.hides(here / name)
        ]
    return found, False


def _is_regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _matches_glob(path: Path, name_glob: str) -> bool:
    return fnmatchcase(name_key(path.name), name_key(name_glob))


def _content_matches(
    access: LocalAccess, paths: list[Path], contains: str
) -> tuple[list[str], bool]:
    matches: list[str] = []
    scanned = 0
    needle = contains.casefold()
    for path in paths:
        raw = _read_regular(access, path, max_bytes=MAX_SEARCHED_BYTES)
        if isinstance(raw, Err):
            continue
        scanned += len(raw.value)
        lines = raw.value.decode("utf-8", errors="replace").splitlines()
        matches += [
            f"{path}:{number}: {line.strip()[:MAX_MATCH_CHARS]}"
            for number, line in enumerate(lines, 1)
            if needle in line.casefold()
        ]
        if len(matches) > MAX_MATCHES:
            return matches, False
        if scanned > MAX_SEARCH_TOTAL_BYTES:
            return matches, True
    return matches, False


def _entry_line(entry: Path) -> str:
    if entry.is_dir():
        return f"{entry.name}/"
    try:
        return f"{entry.name}  {entry.stat().st_size} 字节"
    except OSError:
        return entry.name
