from __future__ import annotations

import io
import urllib.request
from collections.abc import Callable, Sequence
from email.message import Message
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import bot
import config
import tools
import web_tools
from agent.diagnosis import DIAGNOSIS_READS, DISCUSSION_TOOLS
from agent.unattended import UNATTENDED_READS, WEB_TOOLS
from web_tools import require_public_url


@pytest.fixture(autouse=True)
def loaded_bot() -> None:
    assert callable(bot.main)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/y", "  FILE:///tmp/a", "data:,x"])
def test_web_read_reads_only_web_pages(url: str) -> None:
    with pytest.raises(ValueError, match="只读 http 或 https"):
        web_tools.web_read({"url": url})


def test_a_job_run_does_not_index_documents_into_chat_memory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    read_doc = tools.TOOL_REGISTRY["read_doc"]
    monkeypatch.setitem(
        tools.TOOL_REGISTRY,
        "read_doc",
        tools.ToolDef(
            name="read_doc",
            description=read_doc.description,
            identity="",
            claude_schema=read_doc.claude_schema,
            python_func=lambda tool_input: '{"data": {"document": {"content": "x"}}}',
        ),
    )
    with (
        patch("memory.try_index_document") as index,
        patch("memory.get_current_session_id") as chat_session,
    ):
        job_result = tools.execute_tool(
            "run-1", "read_doc", {"doc": "doxA"}, memory_session_id="job:a:run-1"
        )
        chat_result = tools.execute_tool("req-1", "read_doc", {"doc": "doxB"})

    assert job_result.success is True
    assert chat_result.success is True
    assert [call.args[1] for call in index.call_args_list] == [{"doc": "doxB"}]
    assert chat_session.call_count <= 1


def resolver(*addresses: str) -> Callable[[str, None], Sequence[tuple[Any, ...]]]:
    return lambda host, port: [(2, 1, 6, "", (address, 0)) for address in addresses]


@pytest.mark.parametrize(
    "addresses",
    [
        ("127.0.0.1",),
        ("192.168.1.1",),
        ("169.254.169.254",),
        ("10.0.0.2",),
        ("::1",),
        ("93.184.216.34", "10.0.0.1"),
    ],
)
def test_web_read_refuses_local_and_private_addresses(addresses: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="不读本机、内网或保留地址"):
        require_public_url("http://site.example/a", resolve=resolver(*addresses))


def test_web_read_accepts_a_public_address() -> None:
    require_public_url("https://site.example/a", resolve=resolver("93.184.216.34"))


def test_a_redirect_to_a_private_address_is_refused() -> None:
    request = urllib.request.Request("https://site.example/a")
    handler = web_tools._PublicRedirects()

    with pytest.raises(ValueError, match="只读 http 或 https"):
        handler.redirect_request(
            request, io.BytesIO(), 302, "Found", Message(), "file:///etc/passwd"
        )


def test_unattended_jobs_never_get_local_files_or_commands() -> None:
    local = {"local_list", "local_search", "local_read", "run_command", "get_command_results"}

    assert local <= set(tools.TOOL_REGISTRY)
    assert local.isdisjoint(UNATTENDED_READS)


def test_unattended_jobs_never_get_script_tools() -> None:
    assert {"propose_script", "get_script"} <= set(tools.TOOL_REGISTRY)
    assert {"propose_script", "get_script"}.isdisjoint(UNATTENDED_READS)


def test_diagnosis_only_reads() -> None:
    assert set(tools.TOOL_REGISTRY) >= DIAGNOSIS_READS
    assert all(tools.TOOL_REGISTRY[name].category == "read" for name in DIAGNOSIS_READS)
    assert DIAGNOSIS_READS.isdisjoint(
        WEB_TOOLS | {"run_command", "propose_script", "propose_job_change", "get_command_results"}
    )


def test_a_discussion_can_only_read_and_propose() -> None:
    assert DISCUSSION_TOOLS - {"submit_plan"} <= set(tools.TOOL_REGISTRY)
    assert DISCUSSION_TOOLS.isdisjoint(tools.AUDIT_TOOLS)
    assert DISCUSSION_TOOLS.isdisjoint(WEB_TOOLS)
    for name in DISCUSSION_TOOLS - {"submit_plan"}:
        assert tools.TOOL_REGISTRY[name].area in {"local", "jobs"}
        assert tools.TOOL_REGISTRY[name].category == "read"
