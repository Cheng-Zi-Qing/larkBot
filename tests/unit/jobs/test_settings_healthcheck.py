from __future__ import annotations

from jobs.settings import load_settings
from shared.result import Err, Ok

OWNER = {"OWNER_OPEN_ID": "ou_me"}


def test_the_healthcheck_is_off_by_default() -> None:
    result = load_settings(OWNER)

    assert isinstance(result, Ok)
    assert result.value.healthcheck_url is None


def test_a_blank_healthcheck_url_means_off() -> None:
    result = load_settings({**OWNER, "HEALTHCHECK_URL": "  "})

    assert isinstance(result, Ok)
    assert result.value.healthcheck_url is None


def test_an_https_healthcheck_url_is_kept() -> None:
    result = load_settings({**OWNER, "HEALTHCHECK_URL": " https://hc-ping.com/abc "})

    assert isinstance(result, Ok)
    assert result.value.healthcheck_url == "https://hc-ping.com/abc"


def test_a_healthcheck_url_must_be_http_or_https() -> None:
    result = load_settings({**OWNER, "HEALTHCHECK_URL": "hc-ping.com/abc"})

    assert isinstance(result, Err)
    assert result.code == "jobs.invalid_setting"
    assert "HEALTHCHECK_URL" in result.message
