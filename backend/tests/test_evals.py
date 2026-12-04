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
from tests.factories import suite_settings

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


@pytest.mark.parametrize("actual", ["+1 (917) 555-0134", "1-917-555-0134", "+19175550134"])
def test_a_north_american_number_matches_with_or_without_the_country_code(actual: str) -> None:
    assert same_value(field("phone"), "917-555-0134", actual, TZ)


def test_other_numbers_must_match_every_digit() -> None:
    # Only a leading 1 on an 11-digit number is dropped; nothing else is guessed.
    assert not same_value(field("phone"), "917-555-0134", "2-917-555-0134", TZ)
    assert not same_value(field("phone"), "+44 20 7946 0958", "020 7946 0958", TZ)
    assert same_value(field("phone"), "+44 20 7946 0958", "44 20 7946 0958", TZ)


def test_text_and_addresses_match_on_the_expected_words_in_order() -> None:
    assert same_value(field("text"), "Mr. Smith", "mr smith", TZ)
    assert same_value(field("address"), "JFK Terminal 4", "JFK, terminal  4", TZ)
    assert not same_value(field("address"), "JFK Terminal 4", "JFK Terminal 5", TZ)
    assert not same_value(field("text"), "Maria Lopez", "Maria", TZ)
    assert not same_value(field("text"), "Maria Lopez", "Lopez Maria", TZ)


def test_a_short_tail_such_as_city_state_and_zip_is_allowed() -> None:
    expected = "37 Larkmoor Ave"
    assert same_value(field("address"), expected, "37 Larkmoor Ave, New York, NY 10016", TZ)
    # More than four extra words is a different answer, not a tail.
    assert not same_value(
        field("address"), expected, "37 Larkmoor Ave, side door by the blue awning please", TZ
    )
    # Extra words in front are not a tail either.
    assert not same_value(field("address"), expected, "Apartment 5 37 Larkmoor Ave", TZ)


def test_any_listed_answer_counts() -> None:
    answers = ["JFK Terminal 4", "JFK T4", "JFK Airport Terminal 4"]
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
    return load_vertical(load_samples(SAMPLES).vertical, suite_settings().verticals_dir)


def test_the_samples_file_has_30_samples_covering_every_case(config: BusinessConfig) -> None:
    samples = load_samples(SAMPLES)

    assert len(samples.samples) == 30
    assert len({sample.id for sample in samples.samples}) == 30
    tags = {tag for sample in samples.samples for tag in sample.tags}
    assert tags >= REQUIRED_TAGS


def test_every_expected_value_fits_the_form_and_the_lists_are_consistent(
    config: BusinessConfig,
) -> None:
    samples = load_samples(SAMPLES)
    check_samples(samples, config)
    keys = {f.key for f in config.form_fields}
    required = [f.key for f in config.form_fields if f.required]

    for sample in samples.samples:
        expected = sample.expected
        # Unclear: mentioned but ambiguous, so it has no expected value.
        assert set(expected.unclear) <= keys, sample.id
        assert not set(expected.unclear) & set(expected.fields), sample.id
        # Missing: required, not given and not unclear, nothing else.
        given = set(expected.fields) | set(expected.unclear)
        assert sorted(expected.missing) == sorted(k for k in required if k not in given), sample.id


def test_some_samples_expect_an_unclear_field() -> None:
    assert any(sample.expected.unclear for sample in load_samples(SAMPLES).samples)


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
                "unclear": sample.expected.unclear,
            }
        )
    return llm


def test_a_run_with_perfect_answers_scores_every_field_right(config: BusinessConfig) -> None:
    report = run(load_samples(SAMPLES), config, perfect_llm(config))

    assert report.fallbacks == 0
    assert report.overall.accuracy == 1.0
    assert report.missing.accuracy == 1.0
    assert report.unclear.accuracy == 1.0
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


def test_the_command_runs_with_the_mock_provider(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(SAMPLES)], suite_settings()) == 0

    out = capsys.readouterr().out
    assert "Provider: mock" in out
    assert "Fallbacks: 30 of 30" in out


def test_the_command_explains_a_missing_key(capsys: pytest.CaptureFixture[str]) -> None:
    settings = suite_settings(llm_provider="anthropic", anthropic_api_key="")

    assert main([str(SAMPLES)], settings) == 2

    assert "RIDEDESK_ANTHROPIC_API_KEY" in capsys.readouterr().err


def one_sample(
    fields: dict[str, Any], missing: list[str], unclear: list[str] | None = None
) -> SampleSet:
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
                    "expected": {"fields": fields, "missing": missing, "unclear": unclear or []},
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
    # The invented name also drops it from the missing list, which is then wrong.
    assert (report.missing.correct, report.missing.scored) == (0, 1)
    assert [(miss.key, miss.actual) for miss in report.misses] == [
        ("name", "Jess"),
        ("missing", [key for key in required if key != "name"]),
    ]


def test_missing_and_unclear_are_scored_separately(config: BusinessConfig) -> None:
    required = [f.key for f in config.form_fields if f.required]
    others = [key for key in required if key != "vehicle_class"]
    # The model calls the vehicle unclear ("a nice car"), as the sample expects.
    right, wrong = MockLlm(), MockLlm()
    right.queue({"fields": [], "unclear": ["vehicle_class"]})
    wrong.queue({"fields": [], "unclear": []})

    good = run(one_sample({}, others, ["vehicle_class"]), config, right)
    bad = run(one_sample({}, others, ["vehicle_class"]), config, wrong)

    assert (good.missing.correct, good.unclear.correct) == (1, 1)
    assert good.misses == []
    # Reported as missing instead: both lists are wrong, each counted once.
    assert (bad.missing.correct, bad.unclear.correct) == (0, 0)
    assert [miss.key for miss in bad.misses] == ["missing", "unclear"]
    assert "| **Unclear list** | 0 / 1 | 0% |" in render(bad)
