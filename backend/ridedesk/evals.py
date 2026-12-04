"""Measure the intake parser on hand-labelled samples, field by field.

    uv run python -m ridedesk.evals evals/<vertical>.yaml

The samples run through the real parse service with the configured LLM
provider, exactly as the endpoint calls it. With the mock provider every call
falls back, so a run works without a key and scores low. The report is
Markdown, so its table can go straight into the README.
"""

import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy.orm import Session

from ridedesk.adapters.llm import LlmClient
from ridedesk.adapters.registry import LLM, ProviderNotConfiguredError
from ridedesk.booking_form import FormError, validate_fields
from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig, FormField
from ridedesk.intake import NUMBER, IntakeParse, parse_intake
from ridedesk.models import AiCall
from ridedesk.quoting import local_time
from ridedesk.settings import Settings, get_settings

# The kinds of request the samples must cover (S-17.AC-1).
REQUIRED_TAGS = {
    "shorthand",
    "typos",
    "relative_date",
    "missing_fields",
    "multiple_stops",
    "price_mentioned",
    "payment_mentioned",
    "no_price_or_payment",
    "spam",
}

# A list holds every answer that counts as right, for text the model may
# reasonably write another way ("JFK T4" or "JFK Terminal 4").
Value = str | int | float | list[str]


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Datetimes are local times in the samples' timezone, like 2026-12-04T21:00.
    fields: dict[str, Value]
    # Required fields the text does not give at all.
    missing: list[str]
    # Fields the text mentions but leaves ambiguous ("a nice car"): no value, owner checks.
    unclear: list[str] = []


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tags: list[str]
    text: str
    expected: Expected


class SampleSet(BaseModel):
    """A samples file. A fixed now and timezone make relative dates repeatable."""

    model_config = ConfigDict(extra="forbid")

    vertical: str
    timezone: str
    now: AwareDatetime
    samples: list[Sample]


def load_samples(path: Path) -> SampleSet:
    return SampleSet.model_validate(yaml.safe_load(path.read_text()))


def check_samples(samples: SampleSet, config: BusinessConfig) -> None:
    """Raise ValueError when an expected value does not fit its form field."""
    form = {f.key: f for f in config.form_fields}
    for sample in samples.samples:
        for key, value in sample.expected.fields.items():
            try:
                for answer in value if isinstance(value, list) else [value]:
                    validate_fields([form[key]], {key: answer})
            except (KeyError, FormError) as error:
                raise ValueError(f"{sample.id}: {key}: {error}") from error


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str) and NUMBER.match(value.strip()):
        return float(value)
    return None


def _words(value: Any) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(value).lower())


# Extra words a parse may add after the expected text, such as "New York NY 10016".
MAX_TAIL_WORDS = 4


def _phone_digits(value: Any) -> str:
    """The digits, with the leading 1 of an 11-digit North American number dropped."""
    digits = re.sub(r"\D", "", str(value))
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def same_value(form_field: FormField, expected: Any, actual: Any, timezone: str) -> bool:
    """Whether the parsed value counts as the expected one, by the field's type."""
    if isinstance(expected, list):
        return any(same_value(form_field, answer, actual, timezone) for answer in expected)
    match form_field.type:
        case "datetime":
            try:
                return local_time(datetime.fromisoformat(str(expected)), timezone) == local_time(
                    datetime.fromisoformat(str(actual)), timezone
                )
            except ValueError:
                return False
        case "number":
            number = _number(expected)
            return number is not None and number == _number(actual)
        case "select" | "email":
            return str(expected).strip().lower() == str(actual).strip().lower()
        case "phone":
            return _phone_digits(expected) == _phone_digits(actual)
        case _:
            # Text and addresses: the expected words in order, ignoring case and
            # punctuation, then at most a short tail such as the city and ZIP.
            want, got = _words(expected), _words(actual)
            return got[: len(want)] == want and len(got) - len(want) <= MAX_TAIL_WORDS


@dataclass
class FieldScore:
    correct: int = 0
    scored: int = 0

    @property
    def accuracy(self) -> float | None:
        return self.correct / self.scored if self.scored else None

    def add(self, right: bool) -> None:
        self.scored += 1
        self.correct += right


@dataclass(frozen=True)
class Miss:
    sample: str
    key: str
    expected: Any
    actual: Any


@dataclass
class Report:
    samples: int = 0
    fields: dict[str, FieldScore] = field(default_factory=dict)
    overall: FieldScore = field(default_factory=FieldScore)
    missing: FieldScore = field(default_factory=FieldScore)
    unclear: FieldScore = field(default_factory=FieldScore)
    misses: list[Miss] = field(default_factory=list)
    fallbacks: int = 0
    calls: int = 0
    models: set[str] = field(default_factory=set)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    # None when a model is not in the price table or a call returned no usage.
    cost_usd: Decimal | None = Decimal(0)


def scored_fields(config: BusinessConfig) -> list[FormField]:
    """Free notes have no single right wording, so they are not scored."""
    return [f for f in config.form_fields if f.type != "textarea"]


def _score(
    report: Report, form: list[FormField], sample: Sample, parse: IntakeParse, tz: str
) -> None:
    for form_field in form:
        expected = sample.expected.fields.get(form_field.key)
        parsed = parse.fields.get(form_field.key)
        actual = parsed.value if parsed else None
        if expected is None and actual is None:
            continue  # not in the text and not invented: nothing to score
        right = (
            expected is not None
            and actual is not None
            and same_value(form_field, expected, actual, tz)
        )
        report.fields[form_field.key].add(right)
        report.overall.add(right)
        if not right:
            report.misses.append(Miss(sample.id, form_field.key, expected, actual))

    # Each list is right when it holds exactly the expected keys, in any order.
    for name, score, expected_keys, actual_keys in [
        ("missing", report.missing, sample.expected.missing, parse.missing),
        ("unclear", report.unclear, sample.expected.unclear, parse.unclear),
    ]:
        right = set(actual_keys) == set(expected_keys)
        score.add(right)
        if not right:
            report.misses.append(Miss(sample.id, name, expected_keys, actual_keys))


def _add_calls(report: Report, calls: list[AiCall]) -> None:
    for call in calls:
        report.calls += 1
        report.models.add(call.model)
        report.input_tokens += call.input_tokens or 0  # null when no reply came back
        report.output_tokens += call.output_tokens or 0
        report.latency_ms += call.latency_ms
        if report.cost_usd is not None:
            report.cost_usd = None if call.cost_usd is None else report.cost_usd + call.cost_usd


def run(samples: SampleSet, config: BusinessConfig, llm: LlmClient) -> Report:
    report = Report(samples=len(samples.samples))
    form = scored_fields(config)
    report.fields = {f.key: FieldScore() for f in form}
    business_id = uuid.uuid4()
    for sample in samples.samples:
        # The service logs each attempt to the session. This one has no
        # connection and is never flushed, so no database is needed; the rows
        # are read back for tokens and cost.
        with Session() as session:
            parse = parse_intake(
                session, business_id, samples.timezone, config, llm, sample.text, samples.now
            )
            _add_calls(report, [row for row in session.new if isinstance(row, AiCall)])
        report.fallbacks += parse.fallback
        _score(report, form, sample, parse, samples.timezone)
    return report


def _percent(score: FieldScore) -> str:
    return "n/a" if score.accuracy is None else f"{score.accuracy:.0%}"


def _row(name: str, score: FieldScore) -> str:
    return f"| {name} | {score.correct} / {score.scored} | {_percent(score)} |"


def _shown(value: Any) -> str:
    return "nothing" if value is None else f"`{value}`"


def render(report: Report) -> str:
    """The accuracy table, totals and misses, as Markdown."""
    cost = "unknown (a model is not in the price table, or a call returned no usage)"
    if report.cost_usd is not None:
        cost = f"${report.cost_usd:.4f}"
    mean_latency = report.latency_ms // report.calls if report.calls else 0
    lines = [
        "| Field | Correct | Accuracy |",
        "|---|---:|---:|",
        *(_row(key, score) for key, score in report.fields.items()),
        _row("**All fields**", report.overall),
        _row("**Missing list**", report.missing),
        _row("**Unclear list**", report.unclear),
        "",
        f"Fallbacks: {report.fallbacks} of {report.samples}",
        f"Model calls: {report.calls} ({', '.join(sorted(report.models)) or 'none'}), "
        f"{report.input_tokens} input and {report.output_tokens} output tokens, "
        f"cost {cost}, mean latency {mean_latency} ms",
    ]
    if report.misses:
        lines += ["", "### Misses", ""]
        lines += [
            f"- `{miss.sample}` {miss.key}: expected {_shown(miss.expected)}, "
            f"got {_shown(miss.actual)}"
            for miss in report.misses
        ]
    return "\n".join(lines)


def main(argv: list[str], settings: Settings | None = None) -> int:
    if len(argv) != 1:
        print("usage: python -m ridedesk.evals <samples.yaml>", file=sys.stderr)
        return 2
    path = Path(argv[0])
    settings = settings or get_settings()
    try:
        llm = LLM[settings.llm_provider](settings)
    except ProviderNotConfiguredError as error:
        print(f"The {settings.llm_provider} provider is not configured: {error}", file=sys.stderr)
        return 2
    samples = load_samples(path)
    config = load_vertical(samples.vertical, settings.verticals_dir)
    check_samples(samples, config)

    print(f"## Intake parse evals: {samples.vertical}\n")
    print(f"Samples: {len(samples.samples)} from `{path.name}`")
    print(f"Now: {samples.now.isoformat()} ({samples.timezone})")
    model = f" (model {settings.llm_model})" if settings.llm_provider != "mock" else ""
    print(f"Provider: {settings.llm_provider}{model}\n")
    print(render(run(samples, config, llm)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
