"""The eval scoring rules, the samples file, and a run end to end. No database, no network."""

from pathlib import Path
from typing import Any

import pytest

from ridedesk.adapters.llm import MockLlm
from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig, FormField
from ridedesk.evals import (
    REQUIRED_TAGS,
    FieldScore,
    SampleSet,
    check_samples,
    load_samples,
    main,
    render,
    run,
    same_value,
    scored_fields,
)
from ridedesk.settings import get_settings

SAMPLES = Path(__file__).resolve().parent.parent / "evals" / "car_service.yaml"
TZ = "America/New_York"


def field(type_: str, *, key: str = "f", options: list[str] | None = None) -> FormField:
    return FormField.model_validate(
        {"key": key, "label": key, "type": type_, "options": options or []}
    )


@pytest.mark.parametrize(
    ("expected", "actual"),
    [
        ("2026-12-04T21:00", "2026-12-04T21:00:00-05:00"),  # naive is read in the timezone
        ("2026-12-04T21:00", "2026-12-05T02:00:00+00:00"),  # same instant, other offset
        ("2026-07-04T09:30", "2026-07-04T09:30:00-04:00"),  # summer time
    ],
)
def test_datetimes_match_on_the_same_instant(expected: str, actual: str) -> None:
    assert same_value(field("datetime"), expected, actual, TZ)


def test_datetimes_an_hour_apart_do_not_match() -> None:
    assert not same_value(field("datetime"), "2026-12-04T21:00", "2026-12-04T22:00:00-05:00", TZ)


def test_a_datetime_that_cannot_be_read_does_not_match() -> None:
    assert not same_value(field("datetime"), "2026-12-04T21:00", "Friday night", TZ)


@pytest.mark.parametrize(("expected", "actual"), [(4, 4), (4, 4.0), (4, "4"), (2.5, "2.50")])
def test_numbers_match_by_value(expected: Any, actual: Any) -> None:
    assert same_value(field("number"), expected, actual, TZ)


@pytest.mark.parametrize(("expected", "actual"), [(4, 5), (4, "four"), (4, True)])
def test_different_or_unreadable_numbers_do_not_match(expected: Any, actual: Any) -> None:
    assert not same_value(field("number"), expected, actual, TZ)


def test_select_and_email_ignore_case_and_outer_spaces() -> None:
    assert same_value(field("select", options=["suv"]), "suv", " SUV ", TZ)
    assert same_value(field("email"), "Jo@Example.com", "jo@example.com", TZ)
    assert not same_value(field("select", options=["suv", "sedan"]), "suv", "sedan", TZ)


def test_phones_match_on_digits() -> None:
    assert same_value(field("phone"), "917-555-0134", "(917) 555 0134", TZ)
    assert not same_value(field("phone"), "917-555-0134", "917-555-0135", TZ)


def test_text_and_addresses_match_when_every_expected_word_is_there() -> None:
    assert same_value(field("text"), "Mr. Smith", "mr smith", TZ)
    assert same_value(field("address"), "JFK Terminal 4", "JFK, terminal  4", TZ)
    assert same_value(field("address"), "80 Park Ave", "80 Park Ave, New York, NY", TZ)
    assert not same_value(field("address"), "JFK Terminal 4", "JFK Terminal 5", TZ)
    assert not same_value(field("text"), "Maria Lopez", "Maria", TZ)


def test_any_listed_answer_counts() -> None:
    answers = ["JFK Terminal 4", "JFK T4"]
    assert same_value(field("address"), answers, "JFK T4", TZ)
    assert same_value(field("address"), answers, "JFK Airport Terminal 4", TZ)
    assert not same_value(field("address"), answers, "JFK", TZ)


def test_notes_are_not_scored(config: BusinessConfig) -> None:
    kept = [f.key for f in scored_fields(config)]
    assert "notes" not in kept
    assert "pickup" in kept


def test_field_accuracy_is_correct_over_scored() -> None:
    assert FieldScore(correct=3, scored=4).accuracy == 0.75
    assert FieldScore().accuracy is None  # never scored, so no number


@pytest.fixture(scope="module")
def config() -> BusinessConfig:
    return load_vertical(load_samples(SAMPLES).vertical, get_settings().verticals_dir)


def test_the_samples_file_has_30_samples_covering_every_case(config: BusinessConfig) -> None:
    samples = load_samples(SAMPLES)

    assert len(samples.samples) == 30
    assert len({sample.id for sample in samples.samples}) == 30
    tags = {tag for sample in samples.samples for tag in sample.tags}
    assert tags >= REQUIRED_TAGS


def test_every_expected_value_fits_the_form_and_missing_is_consistent(
    config: BusinessConfig,
) -> None:
    samples = load_samples(SAMPLES)
    check_samples(samples, config)
    required = [f.key for f in config.form_fields if f.required]

    for sample in samples.samples:
        # Missing means required and not given, nothing else.
        expected_missing = [key for key in required if key not in sample.expected.fields]
        assert sorted(sample.expected.missing) == sorted(expected_missing), sample.id


def test_a_value_that_does_not_fit_its_field_is_rejected(
    tmp_path: Path, config: BusinessConfig
) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "vertical: car_service\ntimezone: America/New_York\nnow: 2026-12-03T10:00:00-05:00\n"
        "samples:\n  - {id: a, tags: [spam], text: hi,"
        " expected: {fields: {passengers: lots}, missing: []}}\n"
    )

    with pytest.raises(ValueError, match="a: passengers"):
        check_samples(load_samples(bad), config)


def first(value: Any) -> str:
    return str(value[0] if isinstance(value, list) else value)


def perfect_llm(config: BusinessConfig) -> MockLlm:
    """A mock that answers every sample with exactly the expected fields."""
    llm = MockLlm()
    for sample in load_samples(SAMPLES).samples:
        llm.queue(
            {
                "fields": [
                    {"key": key, "value": first(value), "confidence": 1.0}
                    for key, value in sample.expected.fields.items()
                ],
                "unclear": [],
            }
        )
    return llm


def test_a_run_with_perfect_answers_scores_every_field_right(config: BusinessConfig) -> None:
    report = run(load_samples(SAMPLES), config, perfect_llm(config))

    assert report.fallbacks == 0
    assert report.overall.accuracy == 1.0
    assert report.missing.accuracy == 1.0
    assert report.misses == []
    assert report.calls == 30
    assert all(score.accuracy in (1.0, None) for score in report.fields.values())


def test_a_run_with_the_bare_mock_falls_back_and_still_reports(config: BusinessConfig) -> None:
    report = run(load_samples(SAMPLES), config, MockLlm())

    assert report.fallbacks == 30
    assert report.overall.accuracy == 0.0
    text = render(report)
    assert "| Field | Correct | Accuracy |" in text
    assert "| pickup_at |" in text


def test_the_command_runs_with_the_mock_provider(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RIDEDESK_LLM_PROVIDER", "mock")
    get_settings.cache_clear()
    try:
        assert main([str(SAMPLES)]) == 0
    finally:
        get_settings.cache_clear()

    out = capsys.readouterr().out
    assert "Provider: mock" in out
    assert "Fallbacks: 30 of 30" in out


def test_the_command_explains_a_missing_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RIDEDESK_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("RIDEDESK_ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()
    try:
        assert main([str(SAMPLES)]) == 2
    finally:
        get_settings.cache_clear()

    assert "RIDEDESK_ANTHROPIC_API_KEY" in capsys.readouterr().err


def one_sample(fields: dict[str, Any], missing: list[str]) -> SampleSet:
    return SampleSet.model_validate(
        {
            "vertical": "car_service",
            "timezone": TZ,
            "now": "2026-12-03T10:00:00-05:00",
            "samples": [
                {
                    "id": "s",
                    "tags": [],
                    "text": "x",
                    "expected": {"fields": fields, "missing": missing},
                }
            ],
        }
    )


def test_an_invented_field_is_a_miss_and_absent_fields_are_not_scored(
    config: BusinessConfig,
) -> None:
    required = [f.key for f in config.form_fields if f.required]
    llm = MockLlm()
    llm.queue({"fields": [{"key": "name", "value": "Jess", "confidence": 0.9}], "unclear": []})

    report = run(one_sample({}, required), config, llm)

    assert report.overall.correct == 0
    assert report.overall.scored == 1  # only the invented name; the rest is absent on both sides
    assert report.fields["name"].scored == 1
    assert report.fields["hours"].accuracy is None
    assert [(miss.key, miss.actual) for miss in report.misses] == [
        ("name", "Jess"),
        ("missing", [key for key in required if key != "name"]),
    ]
