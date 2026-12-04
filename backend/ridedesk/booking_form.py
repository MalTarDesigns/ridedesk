"""Check a submitted booking against the business's configured form fields."""

import math
import re
from datetime import datetime
from typing import Any

from ridedesk.config.schema import FormField

MAX_TEXT = 2000
# The longest usable address: RFC 5321 caps a forward path at 256 octets,
# including the angle brackets. Messages refuse anything longer too.
MAX_EMAIL = 254
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class FormError(ValueError):
    """Submitted fields that do not fit the form, as (field key, message) pairs."""

    def __init__(self, problems: list[tuple[str, str]]) -> None:
        self.problems = problems
        super().__init__("; ".join(f"{key}: {message}" for key, message in problems))


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check(field: FormField, value: Any) -> str | None:
    """The problem with one non-blank value, or None when it fits the field."""
    if field.type == "number":
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            return "enter a number"
        return "enter a number of 0 or more" if value < 0 else None

    if not isinstance(value, str):
        return "enter text"
    if len(value) > MAX_TEXT:
        return f"keep this under {MAX_TEXT} characters"
    if field.type == "email":
        if len(value.strip()) > MAX_EMAIL:
            return f"keep an email address to {MAX_EMAIL} characters"
        if not EMAIL.match(value.strip()):
            return "enter a valid email address"
    if field.type == "select" and value not in field.options:
        return "choose one of: " + ", ".join(field.options)
    if field.type == "datetime":
        try:
            datetime.fromisoformat(value.strip())
        except ValueError:
            return "enter a date and time like 2027-01-04T18:30"
    return None


def validate_fields(form: list[FormField], submitted: dict[str, Any]) -> dict[str, Any]:
    """Return the cleaned fields (strings trimmed, blanks dropped), or raise FormError.

    Every problem is collected, so a form can show them all at once.
    """
    by_key = {field.key: field for field in form}
    problems = [(key, "not a field on this form") for key in submitted if key not in by_key]
    cleaned: dict[str, Any] = {}

    for field in form:
        value = submitted.get(field.key)
        if _blank(value):
            if field.required:
                problems.append((field.key, "this field is required"))
            continue
        if problem := _check(field, value):
            problems.append((field.key, problem))
            continue
        cleaned[field.key] = value.strip() if isinstance(value, str) else value

    if problems:
        raise FormError(problems)
    return cleaned
