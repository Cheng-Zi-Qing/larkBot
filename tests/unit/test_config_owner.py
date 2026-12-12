from __future__ import annotations

from collections.abc import Callable

import pytest

import config

validate: Callable[[], None] = config.validate


@pytest.fixture(autouse=True)
def valid_llm_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "key")


def test_validate_passes_when_owner_open_id_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OWNER_OPEN_ID", "ou_owner")

    validate()


def test_validate_exits_when_owner_open_id_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OWNER_OPEN_ID", raising=False)

    with pytest.raises(SystemExit) as exit_info:
        validate()

    assert exit_info.value.code == 1
    assert "OWNER_OPEN_ID" in capsys.readouterr().err


def test_validate_exits_on_an_invalid_worker_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OWNER_OPEN_ID", "ou_owner")
    monkeypatch.setenv("JOBS_MAX_WORKERS", "0")

    with pytest.raises(SystemExit):
        validate()
