from __future__ import annotations

import pytest

from shared.errors import InvariantError
from shared.result import Err, Ok, Result


def parse_positive(number: int) -> Result[int]:
    if number > 0:
        return Ok(number)
    return Err("test.not_positive", "number must be positive")


def test_ok_carries_its_value() -> None:
    assert parse_positive(3) == Ok(3)


def test_err_carries_code_and_message() -> None:
    assert parse_positive(0) == Err("test.not_positive", "number must be positive")


def test_ok_is_hashable_because_it_is_frozen() -> None:
    assert hash(Ok(1)) == hash(Ok(1))


def test_invariant_error_is_an_exception() -> None:
    with pytest.raises(InvariantError, match="broken"):
        raise InvariantError("broken")
