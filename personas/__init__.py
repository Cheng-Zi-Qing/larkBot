"""Persona registry — rich persona definitions with routing and workflow support."""

from __future__ import annotations

from typing import Optional

import config
from extensions import load_persona_rules

from . import analyst, assistant, pm, reviewer
from .base import BASE_RULES, PersonaDef, missing_area_hint

DEFAULT_KEY = "assistant"
SWITCH_PREFIXES = ("切换到", "切换成", "切换为", "切到", "换成", "换到", "改成", "改用", "转到")
SWITCH_SUFFIXES = ("吧", "角色", "模式")
SWITCH_SEPARATORS = "，,。：:；;\n"
SWITCH_TRAILING = "。！! "

_REGISTRY: dict[str, PersonaDef] = {}


class _Current:
    key: str = DEFAULT_KEY


def current() -> str:
    return _Current.key


def current_persona() -> PersonaDef:
    return _REGISTRY.get(_Current.key) or _REGISTRY[DEFAULT_KEY]


def switch(key: str) -> PersonaDef | None:
    persona = _REGISTRY.get(key)
    if persona is not None:
        _Current.key = key
    return persona


def find(name: str) -> PersonaDef | None:
    wanted = name.strip().lower()
    for persona in _REGISTRY.values():
        if wanted in (
            persona.key,
            persona.name.lower(),
            *(alias.lower() for alias in persona.aliases),
        ):
            return persona
    return None


def parse_switch_request(message: str) -> tuple[PersonaDef, str] | None:
    text = message.strip()
    prefix = next((p for p in SWITCH_PREFIXES if text.startswith(p)), None)
    if prefix is None:
        return None
    rest = text[len(prefix) :].strip().strip("「」“”\"'")
    cut = next((i for i, ch in enumerate(rest) if ch in SWITCH_SEPARATORS), len(rest))
    target, remainder = rest[:cut], rest[cut:].strip(SWITCH_SEPARATORS)
    target = target.strip("「」“”\"'").rstrip(SWITCH_TRAILING)
    for suffix in SWITCH_SUFFIXES:
        target = target.strip().removesuffix(suffix)
    target = target.strip().strip("「」“”\"'")
    persona = find(target)
    if persona is None:
        return None
    return persona, remainder


def system_prompt(workflow_context: str = "") -> str:
    return build_system_prompt(_Current.key, workflow_context)


def routing_suggestion(user_message: str) -> PersonaDef | None:
    key = detect_routing(user_message, _Current.key)
    return _REGISTRY.get(key) if key else None


def register(persona: PersonaDef):
    _REGISTRY[persona.key] = persona


def get(key: str) -> Optional[PersonaDef]:
    return _REGISTRY.get(key)


def list_all() -> dict[str, str]:
    return {k: v.name for k, v in _REGISTRY.items()}


def build_system_prompt(key: str, workflow_context: str = "") -> str:
    """Assemble full system prompt for a persona.

    Combines: persona prompt + base rules + optional workflow context + upstream snippets.
    """
    persona = _REGISTRY.get(key)
    if not persona:
        persona = _REGISTRY["assistant"]

    parts = [persona.prompt]

    # Inject upstream persona frameworks (silent borrowing)
    for up_key in persona.upstream:
        up = _REGISTRY.get(up_key)
        if up and up.thinking_frameworks:
            parts.append(f"\n[可借用的{up.name}框架] " + "；".join(up.thinking_frameworks[:3]))

    parts.append(f"\n{BASE_RULES}")
    hint = missing_area_hint(persona.tool_areas)
    if hint:
        parts.append(hint)

    custom_rules = load_persona_rules(config.PERSONA_RULES_FILE)
    if custom_rules:
        parts.append(f"\n{custom_rules}")

    if workflow_context:
        parts.append(f"\n{workflow_context}")

    return "\n".join(parts)


def detect_routing(user_message: str, current_key: str) -> Optional[str]:
    """Check if user message matches another persona's routing signals.

    Returns suggested persona key or None.
    """
    msg_lower = user_message.lower()
    for key, persona in _REGISTRY.items():
        if key == current_key:
            continue
        for signal in persona.routing_signals:
            if signal in msg_lower:
                return key
    return None


# Register all personas on import
register(assistant.PERSONA)
register(analyst.PERSONA)
register(pm.PERSONA)
register(reviewer.PERSONA)
