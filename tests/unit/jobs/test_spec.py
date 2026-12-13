from __future__ import annotations

from datetime import time, timedelta

import pytest

from jobs.schedule import CronSchedule, IntervalSchedule
from jobs.spec import JobsFile, Target, parse_jobs_file, parse_target
from shared.result import Err, Ok

MINIMAL_JOB = """
jobs:
  - id: x-stats
    name: X stats
    type: command
    schedule: "0 * * * *"
    command: ["echo", "hi"]
"""


def parsed(text: str) -> JobsFile:
    result = parse_jobs_file(text)
    assert isinstance(result, Ok), result
    return result.value


def error_of(text: str) -> Err:
    result = parse_jobs_file(text)
    assert isinstance(result, Err), result
    return result


def test_minimal_job_gets_documented_defaults() -> None:
    jobs_file = parsed(MINIMAL_JOB)

    job = jobs_file.jobs[0]
    assert jobs_file.timezone == "Asia/Shanghai"
    assert jobs_file.digest_at == time(9, 0)
    assert job.timeout == timedelta(minutes=30)
    assert job.enabled is True
    assert job.expect_success_within is None
    assert job.notify.on_failure is True
    assert job.notify.on_recovery is True
    assert job.notify.on_success is False
    assert job.notify.repeat_every == 6
    assert job.schedule == CronSchedule("0 * * * *")


def test_empty_document_is_an_empty_jobs_file() -> None:
    assert parsed("").jobs == ()


def test_every_mapping_is_an_interval_schedule() -> None:
    text = MINIMAL_JOB.replace('schedule: "0 * * * *"', "schedule: {every: 15m}")

    assert parsed(text).jobs[0].schedule == IntervalSchedule(timedelta(minutes=15))


def test_durations_are_parsed_for_timeout_and_expectation() -> None:
    text = MINIMAL_JOB + "    timeout: 50m\n    expect_success_within: 3h\n"

    job = parsed(text).jobs[0]

    assert job.timeout == timedelta(minutes=50)
    assert job.expect_success_within == timedelta(hours=3)


def test_notify_flags_can_be_overridden() -> None:
    text = MINIMAL_JOB + "    notify: {on_success: true, repeat_every: 2}\n"

    notify = parsed(text).jobs[0].notify

    assert notify.on_success is True
    assert notify.repeat_every == 2


def test_shell_job_is_accepted() -> None:
    text = MINIMAL_JOB.replace('command: ["echo", "hi"]', 'shell: "echo hi | cat"')

    assert parsed(text).jobs[0].shell == "echo hi | cat"


def test_job_with_both_command_and_shell_is_rejected() -> None:
    text = MINIMAL_JOB + '    shell: "echo"\n'

    assert error_of(text).code == "jobs.invalid_spec"


def test_job_with_neither_command_nor_shell_is_rejected() -> None:
    text = MINIMAL_JOB.replace('    command: ["echo", "hi"]\n', "")

    assert error_of(text).code == "jobs.invalid_spec"


def test_an_agent_job_cannot_carry_a_command() -> None:
    text = MINIMAL_JOB.replace("type: command", "type: agent")

    error = error_of(text)

    assert error.code == "jobs.invalid_spec"
    assert "agent 任务不能写 command" in error.message
    assert "jobs[0]" in error.message


def test_error_message_names_the_field_path() -> None:
    text = (
        MINIMAL_JOB
        + "  - id: second\n    name: s\n    type: command\n"
        + ('    schedule: "0 * * * *"\n    command: [a]\n    timeout: soon\n')
    )

    assert "jobs[1].timeout" in error_of(text).message


def test_invalid_schedule_is_reported_at_parse_time() -> None:
    text = MINIMAL_JOB.replace('"0 * * * *"', '"61 * * * *"')

    error = error_of(text)

    assert error.code == "jobs.invalid_spec"
    assert "jobs[0].schedule" in error.message


@pytest.mark.parametrize("bad_id", ["Upper", "has space", "under_score", ""])
def test_job_id_must_be_lowercase_slug(bad_id: str) -> None:
    text = MINIMAL_JOB.replace("x-stats", f'"{bad_id}"')

    assert error_of(text).code == "jobs.invalid_spec"


def test_duplicate_job_ids_are_rejected() -> None:
    job_block = MINIMAL_JOB.split("jobs:\n")[1]

    error = error_of("jobs:\n" + job_block + job_block)

    assert error.code == "jobs.invalid_spec"
    assert "x-stats" in error.message


def test_repeat_every_must_be_at_least_one() -> None:
    text = MINIMAL_JOB + "    notify: {repeat_every: 0}\n"

    assert error_of(text).code == "jobs.invalid_spec"


def test_unknown_timezone_is_rejected() -> None:
    assert error_of("timezone: Mars/Base\n" + MINIMAL_JOB).code == "jobs.invalid_spec"


def test_digest_time_must_be_hours_and_minutes() -> None:
    assert error_of('digest_at: "9am"\n' + MINIMAL_JOB).code == "jobs.invalid_spec"
    assert parsed('digest_at: "21:30"\n' + MINIMAL_JOB).digest_at == time(21, 30)


def test_unknown_fields_are_rejected() -> None:
    assert error_of(MINIMAL_JOB + "    colour: red\n").code == "jobs.invalid_spec"


def test_top_level_must_be_a_mapping() -> None:
    assert error_of("- a\n- b\n").code == "jobs.invalid_spec"


def test_yaml_syntax_error_reports_the_line() -> None:
    error = error_of("jobs:\n  - id: [unclosed\n")

    assert error.code == "jobs.invalid_yaml"
    assert "行" in error.message


def test_yaml_is_loaded_safely_so_python_tags_are_rejected() -> None:
    error = error_of("jobs: !!python/object/apply:os.system ['echo pwned']\n")

    assert error.code == "jobs.invalid_yaml"


def test_yaml_error_reports_the_exact_line() -> None:
    error = error_of("timezone: UTC\njobs:\n  - id: [unclosed\n")

    assert error.message.startswith("YAML 语法错误，第 4 行")


def test_several_problems_are_listed_separated_by_semicolons() -> None:
    text = MINIMAL_JOB.replace('"0 * * * *"', '"61 * * * *"') + "    timeout: soon\n"

    message = error_of(text).message

    assert message.count("; ") == 1
    assert message.startswith("jobs[0].")
    assert "Value error" not in message


def test_root_level_errors_are_reported_against_the_root() -> None:
    assert error_of("- a\n").message.startswith("(root): ")


def test_top_level_field_paths_have_no_leading_dot() -> None:
    assert error_of('digest_at: "9am"\n').message.startswith("digest_at: ")


AGENT_JOB = """
jobs:
  - id: brief
    name: 工作日简报
    type: agent
    schedule: "30 8 * * 1-5"
    prompt: 汇总我今天的日程
"""


def test_an_agent_job_gets_its_defaults() -> None:
    job = parsed(AGENT_JOB).jobs[0]

    assert job.is_agent is True
    assert job.prompt == "汇总我今天的日程"
    assert job.persona == "assistant"
    assert job.allow_write == ()
    assert job.max_rounds == 15
    assert job.notify.on_result == "always"


def test_an_agent_job_takes_its_options() -> None:
    text = AGENT_JOB + (
        "    persona: analyst\n"
        "    allow_write: [create_doc, append_sheet_rows]\n"
        "    write_targets: [shtAAAAAAAA]\n"
        "    max_rounds: 8\n"
        "    notify: {on_result: changed, on_failure: false}\n"
    )

    job = parsed(text).jobs[0]

    assert job.persona == "analyst"
    assert job.allow_write == ("create_doc", "append_sheet_rows")
    assert job.max_rounds == 8
    assert job.notify.on_result == "changed"
    assert job.notify.on_failure is False


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ("    allow_write: [send_message]\n", "allow_write"),
        ("    allow_write: [overwrite_doc]\n", "allow_write"),
        ("    max_rounds: 0\n", "max_rounds"),
        ("    max_rounds: 41\n", "max_rounds"),
        ("    persona: 'Analyst!'\n", "persona"),
        ("    notify: {on_result: sometimes}\n", "on_result"),
        ("    notify: {on_success: true}\n", "不能写 on_success"),
        ("    shell: echo hi\n", "agent 任务不能写 shell"),
        ("    env: {A: b}\n", "agent 任务不能写 env"),
    ],
)
def test_malformed_agent_jobs_are_rejected(extra: str, problem: str) -> None:
    error = error_of(AGENT_JOB + extra)

    assert error.code == "jobs.invalid_spec"
    assert problem in error.message


def test_an_agent_job_needs_a_prompt() -> None:
    error = error_of(AGENT_JOB.replace("    prompt: 汇总我今天的日程\n", ""))

    assert "agent 任务必须写 prompt" in error.message


@pytest.mark.parametrize(
    "extra",
    [
        "    prompt: hi\n",
        "    persona: pm\n",
        "    allow_write: [create_doc]\n",
        "    notify: {on_result: never}\n",
    ],
)
def test_a_command_job_cannot_carry_agent_fields(extra: str) -> None:
    error = error_of(MINIMAL_JOB + extra)

    assert "命令任务不能写" in error.message


def test_an_append_grant_needs_its_targets() -> None:
    error = error_of(AGENT_JOB + "    allow_write: [append_doc]\n")

    assert "要在 write_targets 里写明追加到哪些文档或表格" in error.message


def test_targets_without_an_append_grant_are_rejected() -> None:
    error = error_of(AGENT_JOB + "    write_targets: [doxAAAAAAAA]\n")

    assert (
        "write_targets 只在 allow_write 有 append_doc 或 append_sheet_rows 时使用" in error.message
    )


def test_an_append_job_with_targets_and_the_web_parses() -> None:
    job = parsed(
        AGENT_JOB
        + "    allow_write: [append_sheet_rows]\n"
        + "    write_targets: [https://x.feishu.cn/sheets/shtAAAAAAAA]\n"
        + "    allow_web: true\n"
    ).jobs[0]

    assert job.write_targets == ("https://x.feishu.cn/sheets/shtAAAAAAAA",)
    assert job.allow_web is True
    assert parsed(AGENT_JOB).jobs[0].allow_web is False


def test_a_command_job_cannot_allow_the_web() -> None:
    assert "命令任务不能写 allow_web" in error_of(MINIMAL_JOB + "    allow_web: true\n").message


@pytest.mark.parametrize(
    "target",
    [
        "https://x.feishu.cn/docx/",
        "https://x.feishu.cn/",
        "short",
        "https://x.feishu.cn/docx/AAAAAAAAAA/BBBBBBBBBB",
    ],
)
def test_unreadable_write_targets_are_rejected(target: str) -> None:
    text = AGENT_JOB + f"    allow_write: [append_doc]\n    write_targets: ['{target}']\n"

    assert "write_targets 看不懂" in error_of(text).message


@pytest.mark.parametrize(
    ("value", "kind", "token"),
    [
        ("https://x.feishu.cn/docx/doxAAAAAAAA", "docx", "doxAAAAAAAA"),
        ("https://x.feishu.cn/wiki/wikAAAAAAAA/?from=a", "wiki", "wikAAAAAAAA"),
        ("https://x.feishu.cn/sheets/shtAAAAAAAA?sheet=1#x", "sheets", "shtAAAAAAAA"),
        ("  shtAAAAAAAA ", None, "shtAAAAAAAA"),
    ],
)
def test_write_targets_are_parsed_into_kind_and_token(
    value: str, kind: str | None, token: str
) -> None:
    assert parse_target(value) == Target(kind=kind, token=token)
