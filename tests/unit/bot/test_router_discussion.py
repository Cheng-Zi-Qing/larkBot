from __future__ import annotations

from unittest.mock import patch

import pytest

import config
from bot import router

CHAT = "c-discuss"
OWNER = "ou_owner"


@pytest.fixture(autouse=True)
def owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)


def test_a_discussion_runs_as_a_fresh_owner_turn() -> None:
    with patch.object(router, "_run_task") as run:
        router.start_discussion(CHAT, "我们来讨论怎么修")

    [(request_id, chat_id, sender_id)] = [call.args for call in run.call_args_list]
    assert request_id.startswith("req_")
    assert (chat_id, sender_id) == (CHAT, OWNER)
    assert run.call_args.kwargs == {
        "content": "我们来讨论怎么修",
        "message_id": "",
        "clear_history": True,
        "request": None,
        "supplements": (),
    }
