"""Message templates: `{name}` placeholders filled from a booking's variables.

A placeholder is a plain name only. Attribute access, indexing, conversions and
format specs are refused, so a template written by a business cannot reach
into Python objects. A name with no value is an error, never a blank.
"""

from collections.abc import Mapping
from string import Formatter

# What every booking supplies besides its own form fields (see ridedesk.messages).
STANDARD_VARIABLES = frozenset(
    {
        "business_name",
        "business_phone",
        "business_email",
        "booking_number",
        "pickup_at",
        "pickup_time",
        "vehicle_label",
        "quote_total",
        "payment_instructions",
    }
)

# Standard variables a form field may also be named after. The standard value
# wins: `pickup_at` is the submitted time, shown formatted in the business timezone.
FORM_FIELDS_SHADOWED = frozenset({"pickup_at"})


class TemplateError(ValueError):
    """A malformed template, or one asking for a variable that has no value."""


def _parse(text: str) -> list[tuple[str, str | None]]:
    try:
        parts = list(Formatter().parse(text))
    except ValueError as error:
        raise TemplateError(f"malformed template: {error}") from error
    parsed: list[tuple[str, str | None]] = []
    for literal, name, spec, conversion in parts:
        if name is not None and (not name.isidentifier() or spec or conversion):
            shown = name + (f"!{conversion}" if conversion else "") + (f":{spec}" if spec else "")
            raise TemplateError(f"{{{shown}}} is not a plain variable name")
        parsed.append((literal, name))
    return parsed


def placeholders(text: str) -> list[str]:
    """The variable names a text asks for, in order."""
    return [name for _, name in _parse(text) if name is not None]


def render_text(text: str, variables: Mapping[str, str]) -> str:
    parsed = _parse(text)
    missing = sorted({name for _, name in parsed if name is not None and name not in variables})
    if missing:
        raise TemplateError(f"no value for {', '.join(missing)}")
    return "".join(literal + (variables[name] if name else "") for literal, name in parsed)
