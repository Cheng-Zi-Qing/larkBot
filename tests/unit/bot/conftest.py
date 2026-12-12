from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

import bot.jobs_runtime
import bot.self_check
import personas
from bot.card_actions import CardAction, CardListener
from tests.unit.plans.test_journal import FakePlanDoc


@pytest.fixture(autouse=True)
def no_real_card_listener(monkeypatch: pytest.MonkeyPatch) -> list[Callable[[CardAction], None]]:
    handlers: list[Callable[[CardAction], None]] = []

    def start(on_action: Callable[[CardAction], None]) -> CardListener | None:
        handlers.append(on_action)
        return None

    monkeypatch.setattr(bot.jobs_runtime, "start_card_listener", start)
    return handlers


@pytest.fixture(autouse=True)
def no_real_plan_doc(monkeypatch: pytest.MonkeyPatch) -> FakePlanDoc:
    doc = FakePlanDoc()
    monkeypatch.setattr(bot.jobs_runtime, "build_plan_doc", lambda: doc)
    return doc


@pytest.fixture(autouse=True)
def default_persona() -> Iterator[None]:
    personas.switch(personas.DEFAULT_KEY)
    yield
    personas.switch(personas.DEFAULT_KEY)


@pytest.fixture(autouse=True)
def no_real_self_check(monkeypatch: pytest.MonkeyPatch) -> list[Callable[[str], None]]:
    alerts: list[Callable[[str], None]] = []
    monkeypatch.setattr(
        bot.self_check, "start_in_background", lambda *, alert: alerts.append(alert)
    )
    return alerts
