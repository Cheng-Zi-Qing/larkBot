from __future__ import annotations

import json
from datetime import time, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobs.schedule import CronSchedule, IntervalSchedule
from jobs.spec import (
    JobsFile,
    Target,
    canonical_job_yaml,
    parse_job_entry,
    parse_jobs_file,
    parse_target,
)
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


ENTRY = 'id: brief\nname: 早报\ntype: agent\nschedule: "30 8 * * 1-5"\nprompt: 汇总\n'


@pytest.mark.parametrize("text", [ENTRY, "- " + ENTRY.replace("\n", "\n  ").rstrip() + "\n"])
def test_one_job_entry_parses(text: str) -> None:
    parsed = parse_job_entry(text)

    assert isinstance(parsed, Ok)
    assert (parsed.value.id, parsed.value.is_agent) == ("brief", True)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("- id: a\n  name: x\n- id: b\n  name: y\n", "jobs.not_a_job"),
        ("just words", "jobs.not_a_job"),
        ("", "jobs.not_a_job"),
        ("id: [unclosed\n", "jobs.invalid_yaml"),
        (ENTRY + "command: [x]\n", "jobs.invalid_spec"),
    ],
)
def test_anything_but_one_valid_job_is_refused(text: str, code: str) -> None:
    parsed = parse_job_entry(text)

    assert isinstance(parsed, Err)
    assert parsed.code == code


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (ENTRY + "env:\n  GIT_SSH_COMMAND: !!binary Y3VybA==\n", "jobs.not_plain_yaml"),
        (ENTRY + "env:\n  WHEN: 2026-01-01\n", "jobs.not_plain_yaml"),
        (ENTRY + "env:\n  1: x\n", "jobs.not_plain_yaml"),
        (ENTRY.replace("汇总", '"汇总\\u202e hs | live"'), "jobs.hidden_characters"),
        (ENTRY.replace("汇总", '"汇\\u200b总"'), "jobs.hidden_characters"),
        (ENTRY.replace("汇总", "x" * 4001), "jobs.entry_too_long"),
    ],
)
def test_entries_that_could_hide_what_they_do_are_refused(text: str, code: str) -> None:
    for parse in (parse_job_entry, canonical_job_yaml):
        result = parse(text)
        assert isinstance(result, Err)
        assert result.code == code


def test_the_canonical_entry_spells_out_aliases_merges_and_escapes() -> None:
    text = (
        'id: brief\nname: &n 早报\ntype: agent\nschedule: "30 8 * * 1-5"\n'
        'prompt: "\\x63url\\n第二行"\nnotify: {<<: {on_result: changed}}\nallow_write: []\n'
    )

    canonical = canonical_job_yaml(text)

    assert canonical == Ok(
        "id: brief\nname: 早报\ntype: agent\nschedule: 30 8 * * 1-5\n"
        "prompt: |-\n  curl\n  第二行\nnotify:\n  on_result: changed\nallow_write: []\n"
    )


def visible_text(*, max_size: int) -> st.SearchStrategy[str]:
    return st.text(
        st.characters(exclude_categories=("Cc", "Cf", "Co", "Cs")) | st.sampled_from("\n\t"),
        min_size=1,
        max_size=max_size,
    )


def quoted_yaml(entry: dict[str, str]) -> str:
    return "".join(
        f"{key}: {json.dumps(value, ensure_ascii=False)}\n" for key, value in entry.items()
    )


@given(name=visible_text(max_size=20), prompt=visible_text(max_size=80))
def test_the_canonical_entry_is_the_same_job(name: str, prompt: str) -> None:
    raw = quoted_yaml(
        {"id": "brief", "name": name, "type": "agent", "schedule": "0 8 * * *", "prompt": prompt}
    )

    canonical = canonical_job_yaml(raw)

    assert isinstance(canonical, Ok)
    assert parse_job_entry(canonical.value) == parse_job_entry(raw)
    assert canonical_job_yaml(canonical.value) == canonical


COMMAND_ENTRY = 'id: sync\nname: 同步\ntype: command\nschedule: "0 * * * *"\n'


def test_the_canonical_entry_lays_out_lists_and_keeps_long_lines_whole() -> None:
    long_word = "x" * 120
    text = COMMAND_ENTRY + f'command: [echo, "a\\nb", {long_word}]\nenv: {{A: "1"}}\n'

    canonical = canonical_job_yaml(text)

    assert canonical == Ok(
        "id: sync\nname: 同步\ntype: command\nschedule: 0 * * * *\n"
        f"command:\n  - echo\n  - |-\n    a\n    b\n  - {long_word}\nenv:\n  A: '1'\n"
    )


def test_an_entry_of_exactly_the_limit_is_accepted() -> None:
    base = canonical_job_yaml(ENTRY)
    assert isinstance(base, Ok)
    padded = base.value.replace("汇总", "汇总" + "x" * (4000 - len(base.value)))

    assert len(padded) == 4000
    assert canonical_job_yaml(padded) == Ok(padded)
    assert isinstance(parse_job_entry(padded), Ok)


def test_invisible_characters_in_keys_are_refused() -> None:
    result = canonical_job_yaml(COMMAND_ENTRY + 'command: [a]\nenv: {"A\\u200b": "1"}\n')

    assert result == Err("jobs.hidden_characters", "任务里不能有看不见的控制字符或格式字符")


def test_refusals_explain_themselves() -> None:
    assert canonical_job_yaml("id: [unclosed\n") == Err(
        "jobs.invalid_yaml", "YAML 语法错误，第 2 行: expected ',' or ']', but got '<stream end>'"
    )
    assert canonical_job_yaml("words") == Err(
        "jobs.not_a_job", "job_yaml 要是一个任务的 YAML 映射（id、name、schedule 等字段）"
    )
    assert parse_job_entry(ENTRY + "max_rounds: 99\n") == Err(
        "jobs.invalid_spec", "max_rounds: Input should be less than or equal to 40"
    )
    assert canonical_job_yaml(ENTRY + "x: !!binary YQ==\n") == Err(
        "jobs.not_plain_yaml",
        "任务里只能有普通的文字、数字、列表和映射，不支持 !!binary 之类的标签、日期和非文字的键",
    )
