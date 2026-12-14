from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from agent.approvals import call_signature
from shared.lark_cli import ZERO_WIDTH_SPACE

values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=10),
    lambda children: (
        st.lists(children, max_size=3) | st.dictionaries(st.text(max_size=5), children, max_size=3)
    ),
    max_leaves=8,
)


def test_a_signature_names_the_tool() -> None:
    assert call_signature("send_message", {"chat_id": "oc_a"}).startswith("send_message:")


@given(st.dictionaries(st.text(max_size=5), values, max_size=5))
def test_key_order_does_not_change_the_signature(arguments: dict[str, object]) -> None:
    reversed_order = dict(reversed(list(arguments.items())))

    assert call_signature("t", arguments) == call_signature("t", reversed_order)


def test_surrounding_whitespace_does_not_change_the_signature() -> None:
    assert call_signature("send_mail", {"to": " a@x.com\n", "body": ["hi "]}) == call_signature(
        "send_mail", {"to": "a@x.com", "body": ["hi"]}
    )


def test_another_recipient_is_another_call() -> None:
    to_a = call_signature("send_mail", {"to": "a@x.com", "body": "hi"})
    to_b = call_signature("send_mail", {"to": "b@x.com", "body": "hi"})

    assert to_a != to_b


def test_the_same_arguments_for_another_tool_are_another_call() -> None:
    assert call_signature("create_doc", {"title": "x"}) != call_signature(
        "edit_doc", {"title": "x"}
    )


def test_a_literal_marker_does_not_change_the_signature() -> None:
    marked = {"text": f"{ZERO_WIDTH_SPACE}@.env"}

    assert call_signature("send_message", marked) == call_signature(
        "send_message", {"text": "@.env"}
    )
