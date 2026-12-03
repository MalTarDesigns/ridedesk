import pytest

from ridedesk.templates import TemplateError, placeholders, render_text


def test_placeholders_lists_each_name_in_order() -> None:
    assert placeholders("Hi {name}, see you at {pickup_time}. Bye {name}.") == [
        "name",
        "pickup_time",
        "name",
    ]


def test_doubled_braces_are_literal_text() -> None:
    assert placeholders("Use {{braces}} for {name}") == ["name"]
    assert render_text("Use {{braces}} for {name}", {"name": "Ana"}) == "Use {braces} for Ana"


@pytest.mark.parametrize(
    "text",
    [
        "{name.__class__}",  # attribute access
        "{name[0]}",  # indexing
        "{name!r}",  # conversion
        "{total:>10}",  # format spec
        "{}",  # empty
        "{0}",  # positional
        "Hi {name",  # unclosed
        "Hi name}",  # stray close
    ],
)
def test_anything_but_a_plain_name_is_refused(text: str) -> None:
    with pytest.raises(TemplateError):
        placeholders(text)


def test_render_fills_every_placeholder() -> None:
    text = "Hi {name}, your ride is at {pickup_time}."

    assert render_text(text, {"name": "Ana", "pickup_time": "6:30 PM"}) == (
        "Hi Ana, your ride is at 6:30 PM."
    )


def test_render_fails_naming_every_missing_variable() -> None:
    with pytest.raises(TemplateError) as caught:
        render_text("{name} {pickup_time} {quote_total}", {"name": "Ana"})

    assert str(caught.value) == "no value for pickup_time, quote_total"


def test_a_value_that_looks_like_a_placeholder_is_not_expanded() -> None:
    assert render_text("Notes: {notes}", {"notes": "{name}", "name": "x"}) == "Notes: {name}"
