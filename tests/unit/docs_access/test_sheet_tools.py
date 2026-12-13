from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import config
import tools
from agent.gate import RoundType, classify_round
from agent.planner import PlanState
from docs_access import sheet_tools
from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.tools import DocToolError

SHEET = "https://x.feishu.cn/sheets/shtcnABC"


class ScriptedCli:
    def __init__(self, *replies: dict[str, Any]) -> None:
        self.calls: list[list[str]] = []
        self._replies = list(replies)

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, json.dumps(self._replies.pop(0)), "")

    def flag(self, call: int, name: str) -> str | None:
        argv = self.calls[call]
        return argv[argv.index(name) + 1] if name in argv else None


def ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


TABLE = {"sheet_name": "数据", "columns": ["城市", "销量"], "data": [["北京", 3]]}


def test_an_append_goes_under_an_existing_sub_sheet() -> None:
    cli = ScriptedCli(ok({"sheets": [{"sheet_id": "s1", "title": "数据"}]}), ok({}))

    sheet_tools.write_table({"sheet": SHEET, **TABLE, "mode": "append"}, docs=LarkDocs(run=cli))

    assert cli.calls[0][2] == "+workbook-info"
    assert json.loads(str(cli.flag(1, "--sheets")))["sheets"][0]["mode"] == "append"


def test_an_append_to_a_missing_sub_sheet_is_refused() -> None:
    cli = ScriptedCli(ok({"sheets": [{"sheet_id": "s1", "title": "其他"}]}))

    with pytest.raises(DocToolError, match="没有叫「数据」的子表"):
        sheet_tools.write_table({"sheet": SHEET, **TABLE, "mode": "append"}, docs=LarkDocs(run=cli))

    assert len(cli.calls) == 1


@pytest.mark.parametrize(
    "reply",
    [
        {"sheets": [{"name": "数据", "result": "partial_success"}]},
        {"result": "success", "warnings": ["列被截断"]},
        {"formula_errors": [{"cell": "A1"}]},
    ],
)
def test_a_failure_anywhere_in_the_reply_fails_the_write(reply: dict[str, Any]) -> None:
    cli = ScriptedCli(ok(reply))

    with pytest.raises(DocToolError, match="没有完全成功"):
        sheet_tools.write_table({"sheet": SHEET, **TABLE}, docs=LarkDocs(run=cli))


def test_a_typed_write_goes_through_table_put() -> None:
    cli = ScriptedCli(ok({"updated_cells_count": 4}))

    output = sheet_tools.write_table({"sheet": SHEET, **TABLE}, docs=LarkDocs(run=cli))

    assert cli.calls[0][2] == "+table-put"
    assert json.loads(output) == {"data": {"updated_cells_count": 4}}


@pytest.mark.parametrize("status", [{"result": "partial_success"}, {"status": "failed"}])
def test_a_partial_write_is_a_failure(status: dict[str, str]) -> None:
    cli = ScriptedCli(ok(status))

    with pytest.raises(DocToolError, match="核对"):
        sheet_tools.write_table({"sheet": SHEET, **TABLE}, docs=LarkDocs(run=cli))


def test_a_new_workbook_can_start_with_a_table_or_empty() -> None:
    cli = ScriptedCli(ok({"spreadsheet_token": "shtcnN"}), ok({"spreadsheet_token": "shtcnM"}))

    sheet_tools.create_workbook(
        {"title": "报表", "columns": ["a"], "data": [[1]]}, docs=LarkDocs(run=cli)
    )
    sheet_tools.create_workbook({"title": "空表"}, docs=LarkDocs(run=cli))

    assert json.loads(str(cli.flag(0, "--sheets")))["sheets"][0]["name"] == "Sheet1"
    assert "--sheets" not in cli.calls[1]


def test_a_chart_type_is_checked_before_the_cli() -> None:
    cli = ScriptedCli()

    with pytest.raises(DocToolError, match="chart_type 只能是"):
        sheet_tools.create_chart(
            {"sheet": SHEET, "data_range": "A1:B3", "chart_type": "donut"}, docs=LarkDocs(run=cli)
        )

    assert cli.calls == []


def test_a_chart_is_created() -> None:
    cli = ScriptedCli(ok({"chart_id": "c1"}))

    sheet_tools.create_chart(
        {"sheet": SHEET, "data_range": "A1:B3", "chart_type": "line"}, docs=LarkDocs(run=cli)
    )

    assert cli.flag(0, "--chart-type") == "line"


def test_the_old_read_sheet_reads_a_typed_table() -> None:
    cli = ScriptedCli(ok({"sheets": []}))

    sheet_tools.read_legacy_sheet(
        {"spreadsheet_token": "shtcnABC", "sheet_id": "s1", "range": "A1:B2"},
        docs=LarkDocs(run=cli),
    )

    assert cli.calls[0][2] == "+table-get"
    assert cli.flag(0, "--sheet-id") == "s1"
    assert cli.flag(0, "--range") == "A1:B2"


def test_the_old_create_sheet_puts_headers_above_the_data() -> None:
    cli = ScriptedCli(ok({}))

    sheet_tools.create_legacy_sheet(
        {"title": "成绩", "headers": '["姓名", "分数"]', "data": '[["张三", 95]]'},
        docs=LarkDocs(run=cli),
    )

    assert json.loads(str(cli.flag(0, "--values"))) == [["姓名", "分数"], ["张三", 95]]


def test_the_old_append_sheet_appends_under_the_named_sub_sheet() -> None:
    cli = ScriptedCli(
        ok({"sheets": [{"sheet_id": "s1", "title": "明细"}]}), ok({"updated_cells_count": 3})
    )

    sheet_tools.append_legacy_rows(
        {
            "spreadsheet_token": "shtcnABC",
            "sheet_id": "s1",
            "range": "B1:D1",
            "values": '[["a", 1, true], ["b"]]',
        },
        docs=LarkDocs(run=cli),
    )

    payload = json.loads(str(cli.flag(1, "--sheets")))["sheets"][0]
    assert payload == {
        "name": "明细",
        "columns": ["col1", "col2", "col3"],
        "data": [["a", 1, True], ["b", None, None]],
        "mode": "append",
        "dtypes": {"col2": "int64", "col3": "bool"},
        "start_cell": "B1",
        "header": False,
    }


@pytest.mark.parametrize(
    ("values", "workbook", "problem"),
    [
        ("[]", None, "values 是空的"),
        ('[["a"]]', {"sheets": [{"sheet_id": "s2", "title": "x"}]}, "没有 sheet_id 为 s1"),
    ],
)
def test_the_old_append_sheet_refuses_what_it_cannot_place(
    values: str, workbook: dict[str, Any] | None, problem: str
) -> None:
    cli = ScriptedCli(*([ok(workbook)] if workbook else []))

    with pytest.raises(DocToolError, match=problem):
        sheet_tools.append_legacy_rows(
            {"spreadsheet_token": "shtcnABC", "sheet_id": "s1", "range": "A1", "values": values},
            docs=LarkDocs(run=cli),
        )

    assert len(cli.calls) == (1 if workbook else 0)


def test_the_old_find_sheet_searches_cells() -> None:
    cli = ScriptedCli(ok({"matches": []}))

    sheet_tools.find_legacy_cells(
        {"spreadsheet_token": "shtcnABC", "sheet_id": "s1", "find": "北京"}, docs=LarkDocs(run=cli)
    )

    assert cli.calls[0][2] == "+cells-search"
    assert cli.flag(0, "--find") == "北京"


@pytest.mark.parametrize(
    ("tool", "tool_input", "missing"),
    [
        (sheet_tools.read_table, {}, "sheet"),
        (sheet_tools.write_table, TABLE, "sheet"),
        (sheet_tools.create_workbook, {}, "title"),
        (sheet_tools.read_legacy_sheet, {"spreadsheet_token": "t"}, "sheet_id"),
        (sheet_tools.find_legacy_cells, {"spreadsheet_token": "t", "sheet_id": "s"}, "find"),
    ],
)
def test_missing_arguments_are_named(tool: Any, tool_input: dict[str, Any], missing: str) -> None:
    with pytest.raises(DocToolError, match=f"缺少 {missing}"):
        tool(tool_input, docs=LarkDocs(run=ScriptedCli()))


def test_the_registered_read_sheet_runs_through_the_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    cli = ScriptedCli(ok({"sheets": [{"columns": ["a"]}]}))
    monkeypatch.setattr(doc_tools._Defaults, "docs", LarkDocs(run=cli))

    result = tools.execute_tool("req_s", "read_sheet", {"spreadsheet_token": "t", "sheet_id": "s1"})

    assert result.success is True
    assert cli.calls[0][2] == "+table-get"


@pytest.mark.parametrize(
    ("name", "arguments", "disposition"),
    [
        ("sheet_write", {"sheet": SHEET, **TABLE}, RoundType.HITL_PAUSE),
        ("sheet_write", {"sheet": SHEET, **TABLE, "mode": "append"}, RoundType.TOOL_EXEC),
        ("sheet_create", {"title": "t"}, RoundType.HITL_PAUSE),
        ("sheet_chart", {"sheet": SHEET}, RoundType.TOOL_EXEC),
        ("sheet_read", {"sheet": SHEET}, RoundType.TOOL_EXEC),
    ],
)
def test_only_overwriting_or_new_sheets_need_confirmation(
    name: str, arguments: dict[str, Any], disposition: RoundType
) -> None:
    plan = PlanState(steps=["写表"], confirmed=True, total_steps=1)
    call = SimpleNamespace(id="t1", name=name, input=arguments)

    assert classify_round([call], plan, set(), []) is disposition
