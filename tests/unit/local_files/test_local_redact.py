from __future__ import annotations

import pytest

from local_files.redact import REDACTED, redact


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("key sk-ant-api03-abcdefghijklmnopqrstu done", "key [已打码] done"),
        ("token ghp_abcdefghijklmnopqrstuvwxyz0123 ok", "token [已打码] ok"),
        ("xoxb-1234567890-abcdef", REDACTED),
        ("AKIAABCDEFGHIJKLMNOP", REDACTED),
        ("Authorization: Bearer abc.def.ghijklmnop", "Authorization: [已打码]"),
        ("export OPENAI_API_KEY='abcdef123456'", "export OPENAI_API_KEY=[已打码]"),
        ("password: hunter22", "password: [已打码]"),
        (
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----\nafter",
            "[已打码]\nafter",
        ),
    ],
)
def test_common_secret_shapes_are_masked(text: str, kept: str) -> None:
    assert redact(text) == kept


@pytest.mark.parametrize(
    "text",
    ["const LIMIT = 300", "token = parse(input)", "On branch main\nnothing to commit", "sk-short"],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert redact(text) == text
