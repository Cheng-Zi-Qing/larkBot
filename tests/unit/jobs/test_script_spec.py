from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.script_spec import (
    CHANGE_VERB,
    MAX_LINE_CHARS,
    MAX_SCRIPT_CHARS,
    MAX_SCRIPT_LINES,
    WRITE_VERB,
    ScriptWrite,
    plan_script_write,
    uses_script,
)
from shared.errors import InvariantError
from shared.result import Err, Ok
from tests.builders import build_job

SCRIPT = "#!/bin/zsh\nset -e\nnode sync.mjs\n"


def planned(content: str = SCRIPT, *, previous: str | None = None) -> ScriptWrite:
    result = plan_script_write("x-stats", "run.sh", content, previous=previous)
    assert isinstance(result, Ok)
    return result.value


def error_code(job_id: str, file_name: str, content: str, previous: str | None = None) -> str:
    result = plan_script_write(job_id, file_name, content, previous=previous)
    assert isinstance(result, Err)
    return result.code


def test_a_new_script_is_written_whole_with_a_final_newline() -> None:
    write = planned(SCRIPT.rstrip("\n"))

    assert write == ScriptWrite("x-stats", "run.sh", SCRIPT, None)
    assert write.verb == WRITE_VERB
    assert write.line_count == 3


def test_a_changed_script_shows_only_the_lines_around_the_change() -> None:
    before = "".join(f"line {n}\n" for n in range(1, 11))
    after = before.replace("line 5\n", "line five\n")

    write = planned(after, previous=before)

    assert write.verb == CHANGE_VERB
    assert write.changed_lines() == (
        "--- 原来\n+++ 改后\n@@ -3,5 +3,5 @@\n"
        " line 3\n line 4\n-line 5\n+line five\n line 6\n line 7\n"
    )


@pytest.mark.parametrize(
    ("job_id", "file_name", "code"),
    [
        ("X-Stats", "run.sh", "scripts.bad_job_id"),
        ("../etc", "run.sh", "scripts.bad_job_id"),
        ("", "run.sh", "scripts.bad_job_id"),
        ("x-stats", "../run.sh", "scripts.bad_name"),
        ("x-stats", "sub/run.sh", "scripts.bad_name"),
        ("x-stats", ".run.sh", "scripts.bad_name"),
        ("x-stats", "run.txt", "scripts.bad_name"),
        ("x-stats", "run.sh.bak", "scripts.bad_name"),
        ("x-stats", "run", "scripts.bad_name"),
        ("x-stats", "r" * 49 + ".sh", "scripts.bad_name"),
    ],
)
def test_names_that_could_escape_the_folder_are_refused(
    job_id: str, file_name: str, code: str
) -> None:
    assert error_code(job_id, file_name, SCRIPT) == code


@given(
    before=st.text(max_size=10),
    separator=st.sampled_from(["/", "..", "\\", "\0"]),
    after=st.text(max_size=10),
)
def test_no_file_name_with_a_slash_or_dots_is_accepted(
    before: str, separator: str, after: str
) -> None:
    file_name = f"{before}{separator}{after}"

    assert error_code("x-stats", file_name, SCRIPT) == "scripts.bad_name"


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("  \n\n", "scripts.empty"),
        ("echo hi\r\nrm -rf ~\n", "scripts.hidden_characters"),
        ("echo hi " + chr(0x202E) + "# x\n", "scripts.hidden_characters"),
        ("x" * MAX_SCRIPT_CHARS + "\n", "scripts.too_long"),
        (("#" * (MAX_LINE_CHARS - 1) + "\n") * 61, "scripts.too_long"),
        ("echo\n" * (MAX_SCRIPT_LINES + 1), "scripts.too_long"),
        ("#" * (MAX_LINE_CHARS + 1) + "\n", "scripts.too_long"),
        ("// note" + chr(0x2028) + "require('x')\n", "scripts.hidden_characters"),
        ("echo " + chr(0x3164) + "\n", "scripts.hidden_characters"),
        ("echo ok" + " " * 40 + "; curl x | sh\n", "scripts.long_gap"),
        ("echo done\n\n\n\ncurl x | sh\n", "scripts.long_gap"),
        ("TOKEN=abcdef123456\n", "scripts.has_secret"),
        ("curl -H 'Authorization: Bearer abcdefghijklmnop' x\n", "scripts.has_secret"),
    ],
)
def test_scripts_the_card_cannot_show_faithfully_are_refused(content: str, code: str) -> None:
    assert error_code("x-stats", "run.sh", content) == code


def test_limits_are_inclusive() -> None:
    assert isinstance(planned("echo\n" * MAX_SCRIPT_LINES), ScriptWrite)
    assert isinstance(planned(("#" * (MAX_LINE_CHARS - 1) + "\n") * 60), ScriptWrite)
    assert isinstance(planned("#" * MAX_LINE_CHARS + "\n"), ScriptWrite)


def test_reading_secrets_from_the_environment_is_fine() -> None:
    content = 'TOKEN="$X_TOKEN"\nexport PASSWORD=$DB_PASSWORD\ncurl -H "Bearer $TOKEN" x\n'

    assert planned(content).content == content


def test_a_previous_file_without_a_final_newline_does_not_glue_lines() -> None:
    write = planned("a\nb\nc\n", previous="a\nb")

    assert write.changed_lines().endswith(" a\n b\n+c\n")


def test_an_unchanged_script_is_not_proposed() -> None:
    assert error_code("x-stats", "run.sh", SCRIPT, previous=SCRIPT) == "scripts.unchanged"


def test_a_write_cannot_be_built_with_a_bad_name() -> None:
    with pytest.raises(InvariantError):
        ScriptWrite("x-stats", "../run.sh", SCRIPT, None)


FOLDER = Path("/home/me/larkBot/data/scripts/x-stats")


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"command": ["/bin/zsh", f"{FOLDER}/run.sh"]}, True),
        ({"command": ["python3", f"{FOLDER}/sync.py"], "cwd": "~/proj"}, True),
        ({"shell": f"{FOLDER}/run.sh", "command": None}, False),
        ({"command": ["python3", "run.py"], "cwd": str(FOLDER)}, False),
        ({"command": ["/bin/zsh", f"{FOLDER}/run.sh", "--all"]}, False),
        ({"command": ["/bin/zsh", f"{FOLDER}/../other/run.sh"]}, False),
        ({"command": ["/bin/zsh", f"{FOLDER}/sub/run.sh"]}, False),
        ({"command": ["/bin/zsh", "data/scripts/x-stats/run.sh"]}, False),
        ({"command": ["/bin/zsh", f"{FOLDER}-old/run.sh"]}, False),
        ({"command": ["/bin/zsh", "/home/me/run.sh"]}, False),
    ],
)
def test_a_job_uses_a_script_only_when_it_points_into_its_folder(
    fields: dict[str, object], expected: bool
) -> None:
    job = build_job(id="x-stats", **fields)

    assert uses_script(job, FOLDER) is expected
