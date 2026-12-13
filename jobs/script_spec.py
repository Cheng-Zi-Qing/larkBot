from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from jobs.spec import JOB_ID_PATTERN, JobSpec
from local_files.redact import redact
from shared.errors import InvariantError
from shared.hidden_text import has_invisible_characters
from shared.result import Err, Ok, Result

SCRIPT_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}\.(?:sh|zsh|py|mjs|js|ts|rb)$"
MAX_SCRIPT_CHARS = 12_000
MAX_SCRIPT_LINES = 300
MAX_LINE_CHARS = 200
LONG_GAPS = ("\n\n\n\n", " " * 40, "\t" * 10)
INTERPRETER_ARGUMENTS = 2
DIFF_CONTEXT_LINES = 2
WRITE_VERB = "写入脚本"
CHANGE_VERB = "修改脚本"
NAME_RULE = "文件名只能用字母、数字、_、-，以 .sh .zsh .py .mjs .js .ts .rb 结尾"


@dataclass(frozen=True)
class ScriptWrite:
    job_id: str
    file_name: str
    content: str
    previous: str | None

    def __post_init__(self) -> None:
        if names_problem(self.job_id, self.file_name) is not None:
            raise InvariantError(f"脚本名不合法：{self.job_id}/{self.file_name}")

    @property
    def verb(self) -> str:
        return WRITE_VERB if self.previous is None else CHANGE_VERB

    @property
    def line_count(self) -> int:
        return self.content.count("\n")

    def changed_lines(self) -> str:
        before = self.previous or ""
        if before and not before.endswith("\n"):
            before += "\n"
        return "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                self.content.splitlines(keepends=True),
                fromfile="原来",
                tofile="改后",
                n=DIFF_CONTEXT_LINES,
            )
        )


def names_problem(job_id: str, file_name: str) -> Err | None:
    if re.fullmatch(JOB_ID_PATTERN, job_id) is None:
        return Err("scripts.bad_job_id", "job_id 只能用小写字母、数字和 -")
    if re.fullmatch(SCRIPT_NAME_PATTERN, file_name) is None:
        return Err("scripts.bad_name", NAME_RULE)
    return None


def plan_script_write(
    job_id: str, file_name: str, content: str, *, previous: str | None
) -> Result[ScriptWrite]:
    problem = names_problem(job_id, file_name)
    if problem is not None:
        return problem
    text = content if content.endswith("\n") else f"{content}\n"
    if not text.strip():
        return Err("scripts.empty", "脚本是空的")
    problem = _content_problem(text)
    if problem is not None:
        return problem
    if text == previous:
        return Err("scripts.unchanged", "脚本和现在的内容一样，不用改")
    return Ok(ScriptWrite(job_id, file_name, text, previous))


def _content_problem(text: str) -> Err | None:
    if has_invisible_characters(text):
        return Err(
            "scripts.hidden_characters", "脚本里不能有看不见的字符（控制字符、格式字符、隐形换行）"
        )
    lines = text.splitlines()
    too_long = len(text) > MAX_SCRIPT_CHARS or len(lines) > MAX_SCRIPT_LINES
    if too_long or any(len(line) > MAX_LINE_CHARS for line in lines):
        return Err(
            "scripts.too_long",
            f"脚本不能超过 {MAX_SCRIPT_LINES} 行、{MAX_SCRIPT_CHARS} 个字符，"
            f"每行不能超过 {MAX_LINE_CHARS} 个字符；长的拆成几个脚本",
        )
    if any(gap in text for gap in LONG_GAPS):
        return Err("scripts.long_gap", "脚本里不能有成片的空行或空白，卡片上会看漏后面的内容")
    if redact(text) != text:
        return Err(
            "scripts.has_secret", "脚本里像是写了密钥或密码；密钥放进 env_file，脚本里读环境变量"
        )
    return None


def uses_script(job: JobSpec, script_dir: Path) -> bool:
    command = job.command or ()
    if job.is_agent or job.shell is not None or len(command) != INTERPRETER_ARGUMENTS:
        return False
    target = Path(command[1])
    return target.is_absolute() and target.parent == script_dir and ".." not in target.parts
